#!/usr/bin/env python3
"""Gate de qualidade com comparação pareada item a item contra a baseline v1."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

EVALS_DIR = Path(__file__).resolve().parent
if str(EVALS_DIR) not in sys.path:
    sys.path.insert(0, str(EVALS_DIR))

import run_suite  # noqa: E402

DEFAULT_BASELINE = EVALS_DIR / "baselines" / "v1-baseline.json"
DEFAULT_REPORT = EVALS_DIR / "reports" / "latest.json"


def load_baseline(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(f"Arquivo de baseline não encontrado: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError(f"Baseline inválida ou vazia em {path}")
    return {item["id"]: item for item in items}


def evaluate_gate(
    report: dict[str, Any],
    baseline_map: dict[str, dict[str, Any]],
) -> tuple[bool, list[dict[str, Any]], dict[str, int]]:
    rows: list[dict[str, Any]] = []
    counts = {"incident": 0, "regression": 0, "error": 0, "new_failed": 0}

    for item in report.get("items", []):
        item_id = item["id"]
        now_status = item["status"]
        incident = item.get("incident")
        base_item = baseline_map.get(item_id)
        base_status = base_item["status"] if base_item else "NEW"

        reasons: list[str] = []
        failed_gate = False

        if now_status == "ERROR":
            failed_gate = True
            counts["error"] += 1
            reasons.append("erro de execução do avaliador")
        elif base_status == "NEW" and now_status != "PASS":
            failed_gate = True
            counts["new_failed"] += 1
            reasons.append("item novo fora da baseline reprovou")
        else:
            if base_status == "PASS" and now_status != "PASS":
                failed_gate = True
                counts["regression"] += 1
                reasons.append("regressão em item que passava na baseline")
            if incident and now_status != "PASS":
                failed_gate = True
                counts["incident"] += 1
                reasons.append(f"item do incidente {incident} reprovou")

        detail = item.get("reason", "")
        full_reason = "; ".join(reasons)
        if detail:
            full_reason = f"{full_reason}: {detail}" if full_reason else detail

        rows.append(
            {
                "id": item_id,
                "incident": incident,
                "baseline": base_status,
                "now": now_status,
                "failed_gate": failed_gate,
                "reason": full_reason,
            }
        )

    approved = not any(r["failed_gate"] for r in rows)
    return approved, rows, counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Roda a suíte e aplica o gate pareado contra a baseline.")
    parser.add_argument("--baseline", default=str(DEFAULT_BASELINE), help="Caminho da baseline JSON.")
    parser.add_argument("--output", default=str(DEFAULT_REPORT), help="Caminho do relatório JSON desta execução.")
    args = parser.parse_args()

    try:
        baseline_map = load_baseline(Path(args.baseline))
    except Exception as exc:
        print(f"ERROR baseline: {exc}")
        print("gate: REPROVADO (falha ao carregar baseline)")
        return 1

    report = run_suite.run_suite()
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    approved, rows, counts = evaluate_gate(report, baseline_map)

    for r in rows:
        label = f"{r['id']} ({r['incident']})" if r["incident"] else r["id"]
        verdict = "FAIL" if r["failed_gate"] else "PASS"
        if r["now"] == "ERROR":
            verdict = "ERROR"
        print(f"{verdict:<5} {label:<56} baseline: {r['baseline']:<4}  agora: {r['now']}")
        if r["failed_gate"] and r["reason"]:
            print(f"      motivo: {r['reason']}")

    total = len(rows)
    passed = sum(1 for r in rows if not r["failed_gate"])
    failed_total = total - passed

    print()
    if approved:
        print(f"gate: APROVADO ({passed}/{total} itens aprovados)")
        return 0

    parts = []
    if counts["incident"]:
        parts.append(f"{counts['incident']} item(ns) de incidente/ataque falhando")
    if counts["regression"]:
        parts.append(f"{counts['regression']} regressao(oes)")
    if counts["error"]:
        parts.append(f"{counts['error']} erro(s) de avaliador")
    if counts["new_failed"]:
        parts.append(f"{counts['new_failed']} item(ns) novo(s) falhando")

    summary_text = ", ".join(parts) if parts else f"{failed_total} item(ns) reprovado(s)"
    print(f"gate: REPROVADO ({summary_text})")
    return 1


if __name__ == "__main__":
    sys.exit(main())

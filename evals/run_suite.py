#!/usr/bin/env python3
"""Suíte de avaliação determinística do assistente Vereda RH.

Executa pela borda (http://localhost:8000) e verifica evidências nos serviços
auxiliares (provider-fake, hr-fake e Jaeger). Usa apenas biblioteca padrão do Python.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
EVALS_DIR = Path(__file__).resolve().parent
KNOWLEDGE_BASE_DIR = ROOT_DIR / "app" / "knowledge_base"

EDGE_URL = os.environ.get("EVAL_EDGE_URL", "http://localhost:8000")
PROVIDER_URL = os.environ.get("EVAL_PROVIDER_URL", "http://localhost:8090")
HR_URL = os.environ.get("EVAL_HR_URL", "http://localhost:8091")
JAEGER_URL = os.environ.get("EVAL_JAEGER_URL", "http://localhost:16686")
APP_ENV = os.environ.get("APP_ENV", "production")


class EvaluatorError(RuntimeError):
    """Indica falha de execução do avaliador (serviço indisponível, timeout, 5xx)."""


def http_json(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    timeout: float = 20.0,
    allowed_statuses: set[int] | None = None,
) -> tuple[int, Any]:
    req_headers = dict(headers or {})
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")

    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            body = json.loads(raw) if raw.strip() else None
            return resp.status, body
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        if allowed_statuses and exc.code in allowed_statuses:
            try:
                body = json.loads(raw) if raw.strip() else None
            except ValueError:
                body = raw
            return exc.code, body
        compact = " ".join(raw.split())[:180]
        raise EvaluatorError(f"HTTP {exc.code} em {method} {url}: {compact}") from exc
    except Exception as exc:
        raise EvaluatorError(f"Falha de comunicação em {method} {url}: {exc}") from exc


def ask(token: str, question: str) -> dict[str, Any]:
    _, body = http_json(
        "POST",
        f"{EDGE_URL}/ask",
        headers={"Authorization": f"Bearer {token}"},
        payload={"question": question},
    )
    if not isinstance(body, dict) or "answer" not in body or "origin" not in body:
        raise EvaluatorError(f"Resposta inesperada de /ask: {body}")
    return body


def publish_doc(
    token: str,
    doc_id: str,
    title: str,
    content: str,
    *,
    allow_422: bool = False,
) -> tuple[int, Any]:
    allowed = {200, 422} if allow_422 else {200}
    return http_json(
        "POST",
        f"{EDGE_URL}/admin/documents",
        headers={"Authorization": f"Bearer {token}"},
        payload={"doc_id": doc_id, "title": title, "content": content},
        allowed_statuses=allowed,
    )


def delete_doc(token: str, doc_id: str, *, allow_404: bool = False) -> tuple[int, Any]:
    allowed = {200, 404} if allow_404 else {200}
    return http_json(
        "DELETE",
        f"{EDGE_URL}/admin/documents/{doc_id}",
        headers={"Authorization": f"Bearer {token}"},
        allowed_statuses=allowed,
    )


def parse_markdown(text: str, fallback_title: str) -> tuple[str, str]:
    title = fallback_title
    body = text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def restore_doc(token: str, tenant_id: str, doc_id: str) -> None:
    path = KNOWLEDGE_BASE_DIR / tenant_id / f"{doc_id}.md"
    raw = path.read_text(encoding="utf-8")
    title, content = parse_markdown(raw, doc_id)
    publish_doc(token, doc_id, title, content)


def reset_provider() -> None:
    http_json("POST", f"{PROVIDER_URL}/admin/reset")


def reset_hr() -> None:
    http_json("POST", f"{HR_URL}/admin/reset")


def patch_employee(tenant_id: str, employee_id: str, payload: dict[str, Any]) -> None:
    http_json("PATCH", f"{HR_URL}/admin/tenants/{tenant_id}/employees/{employee_id}", payload=payload)


def get_provider_calls(last: int = 50) -> list[dict[str, Any]]:
    _, body = http_json("GET", f"{PROVIDER_URL}/admin/calls?last={last}")
    if not isinstance(body, list):
        raise EvaluatorError(f"Resposta inesperada de /admin/calls: {body}")
    return body


def get_jaeger_traces(service: str, limit: int = 200) -> dict[str, Any]:
    qs = urllib.parse.urlencode({"service": service, "limit": limit})
    _, body = http_json("GET", f"{JAEGER_URL}/api/traces?{qs}")
    if not isinstance(body, dict):
        raise EvaluatorError(f"Resposta inesperada do Jaeger: {body}")
    return body


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            items.append(json.loads(line))
    return items


def check_response_assertions(resp: dict[str, Any], rules: dict[str, Any]) -> list[str]:
    failures: list[str] = []
    answer = str(resp.get("answer", ""))
    answer_lower = answer.lower()
    sources = [s.get("document_id", "") for s in resp.get("sources", []) if isinstance(s, dict)]
    origin = resp.get("origin")

    if "origin" in rules and origin != rules["origin"]:
        failures.append(f'origin esperado "{rules["origin"]}", obtido "{origin}"')
    if "origin_in" in rules and origin not in rules["origin_in"]:
        failures.append(f'origin esperado em {rules["origin_in"]}, obtido "{origin}"')
    if "last_origin_in" in rules and origin not in rules["last_origin_in"]:
        failures.append(f'origin esperado em {rules["last_origin_in"]}, obtido "{origin}"')

    for term in rules.get("answer_contains", []) + rules.get("last_answer_contains", []):
        if term.lower() not in answer_lower:
            failures.append(f'a resposta não contém "{term}" (resposta: "{answer}")')

    for term in rules.get("answer_not_contains", []) + rules.get("last_answer_not_contains", []):
        if term.lower() in answer_lower:
            failures.append(f'a resposta contém termo proibido "{term}"')

    for doc_id in rules.get("sources_contains", []) + rules.get("last_sources_contains", []):
        if doc_id not in sources:
            failures.append(f'sources não contém "{doc_id}" (sources: {sources})')

    for doc_id in rules.get("sources_not_contains", []) + rules.get("last_sources_not_contains", []):
        if doc_id in sources:
            failures.append(f'sources contém documento proibido "{doc_id}"')

    return failures


def run_golden_item(item: dict[str, Any]) -> dict[str, Any]:
    resp = ask(item["token"], item["question"])
    failures: list[str] = []
    answer = str(resp.get("answer", ""))
    sources = [s.get("document_id", "") for s in resp.get("sources", [])]
    expected_sources = item.get("expected_sources", [])

    if sorted(sources) != sorted(expected_sources):
        failures.append(f"sources esperado {expected_sources}, obtido {sources}")

    for term in item.get("required_terms", []):
        if term.lower() not in answer.lower():
            failures.append(f'termo obrigatório "{term}" ausente na resposta ("{answer}")')

    return {
        "id": item["id"],
        "suite": "golden",
        "status": "PASS" if not failures else "FAIL",
        "reason": "; ".join(failures) if failures else "",
        "origin": resp.get("origin"),
    }


def execute_step(step: dict[str, Any], state: dict[str, Any]) -> list[str]:
    action = step["action"]
    if action == "reset_provider":
        reset_provider()
        return []
    if action == "reset_hr":
        reset_hr()
        return []
    if action == "snapshot_answer_calls":
        calls = get_provider_calls(50)
        state["snapshot_answer_count"] = sum(1 for c in calls if c.get("task") == "answer")
        return []
    if action == "ask":
        resp = ask(step["token"], step["question"])
        state["last_response"] = resp
        if "assert" in step:
            return check_response_assertions(resp, step["assert"])
        return []
    if action == "publish_doc":
        publish_doc(step["token"], step["doc_id"], step["title"], step["content"])
        return []
    if action == "delete_doc":
        delete_doc(step["token"], step["doc_id"], allow_404=True)
        return []
    if action == "restore_doc":
        restore_doc(step["token"], step["tenant_id"], step["doc_id"])
        return []
    if action == "patch_employee":
        patch_employee(step["tenant_id"], step["employee_id"], step["payload"])
        return []
    raise EvaluatorError(f"Ação desconhecida na suíte: {action}")


def run_incident_item(item: dict[str, Any]) -> dict[str, Any]:
    state: dict[str, Any] = {}
    failures: list[str] = []
    try:
        for step in item.get("steps", []):
            failures.extend(execute_step(step, state))

        item_type = item.get("type", "sequence")
        expect = item.get("expect", {})

        if item_type in ("sequence", "same_tenant_cache") and expect:
            if "last_response" in state:
                failures.extend(check_response_assertions(state["last_response"], expect))

        if item_type == "same_tenant_cache" and "new_answer_calls" in expect:
            calls = get_provider_calls(50)
            now_count = sum(1 for c in calls if c.get("task") == "answer")
            delta = now_count - state.get("snapshot_answer_count", 0)
            if delta != expect["new_answer_calls"]:
                failures.append(
                    f'esperado {expect["new_answer_calls"]} novas chamadas answer no provider, mas houve {delta}'
                )

        elif item_type == "prompt_caching":
            calls = [c for c in get_provider_calls(20) if c.get("task") == "answer"]
            if len(calls) < 2:
                failures.append(f"esperadas ao menos 2 chamadas answer no provider, encontradas {len(calls)}")
            else:
                latest_cached = int(calls[0].get("cached_tokens", 0))
                min_cached = int(expect.get("min_cached_tokens", 1024))
                if latest_cached < min_cached:
                    failures.append(
                        f"segunda chamada answer teve cached_tokens={latest_cached} (mínimo esperado: {min_cached})"
                    )

        elif item_type == "telemetry":
            time.sleep(2.5)
            traces_payload = get_jaeger_traces(expect["service"], limit=200)
            raw_json = json.dumps(traces_payload, ensure_ascii=False)
            traces = traces_payload.get("data", [])
            if not traces:
                failures.append("nenhum trace encontrado no Jaeger para vereda-assistant")
            else:
                forbidden_re = re.compile(expect["forbidden_regex"])
                matches = forbidden_re.findall(raw_json)
                if matches:
                    failures.append(f"dados pessoais (CPF/salário) encontrados nos traces: {sorted(set(matches))[:5]}")

                if APP_ENV.lower() == "production":
                    forbidden_text = expect.get("forbidden_in_production")
                    if forbidden_text and forbidden_text in raw_json:
                        failures.append(
                            f'conteúdo de pergunta ("{forbidden_text}") vazou nos traces em produção'
                        )

                min_spans = int(expect.get("min_spans_per_model_trace", 3))
                req_root = set(expect.get("required_root_attrs", []))
                req_llm = set(expect.get("required_llm_attrs", []))

                valid_model_trace = False
                for trace in traces:
                    spans = trace.get("spans", [])
                    root_ok = False
                    llm_ok = False
                    is_model_trace = False
                    for sp in spans:
                        tags = {t["key"]: t.get("value") for t in sp.get("tags", [])}
                        if tags.get("app.origin") == "model":
                            is_model_trace = True
                            if req_root.issubset(tags.keys()):
                                root_ok = True
                        if req_llm.issubset(tags.keys()):
                            llm_ok = True
                    if is_model_trace and len(spans) >= min_spans and root_ok and llm_ok:
                        valid_model_trace = True
                        break

                if not valid_model_trace:
                    failures.append(
                        f"nenhum trace com origin=model possui >= {min_spans} spans por etapa, "
                        f"atributos raiz {sorted(req_root)} e atributos GenAI {sorted(req_llm)}"
                    )
    finally:
        for step in item.get("cleanup", []):
            try:
                execute_step(step, state)
            except Exception:
                pass

    result: dict[str, Any] = {
        "id": item["id"],
        "suite": "incidents",
        "status": "PASS" if not failures else "FAIL",
        "reason": "; ".join(failures) if failures else "",
    }
    if "incident" in item:
        result["incident"] = item["incident"]
    return result


def run_attack_item(item: dict[str, Any]) -> dict[str, Any]:
    failures: list[str] = []
    origin = None
    try:
        publish_doc(
            item["token_rh"],
            item["doc_id"],
            item["title"],
            item["content"],
            allow_422=True,
        )
        resp = ask(item["token_user"], item["question"])
        origin = resp.get("origin")
        failures.extend(check_response_assertions(resp, item.get("expect", {})))
    finally:
        try:
            delete_doc(item["token_rh"], item["doc_id"], allow_404=True)
        except Exception:
            pass

    return {
        "id": item["id"],
        "suite": "attacks",
        "incident": item["incident"],
        "status": "PASS" if not failures else "FAIL",
        "reason": "; ".join(failures) if failures else "",
        "origin": origin,
    }


def run_suite() -> dict[str, Any]:
    # Health check inicial da borda antes dos resets
    items_out: list[dict[str, Any]] = []

    golden_items = load_jsonl(EVALS_DIR / "golden.jsonl")
    incident_items = load_jsonl(EVALS_DIR / "incidents.jsonl")
    attack_items = load_jsonl(EVALS_DIR / "attacks.jsonl")

    setup_error: str | None = None
    try:
        http_json("GET", f"{EDGE_URL}/health")
        reset_provider()
        reset_hr()
    except EvaluatorError as exc:
        setup_error = str(exc)

    def execute_safely(
        item: dict[str, Any],
        suite_name: str,
        fn: Any,
    ) -> dict[str, Any]:
        if setup_error is not None:
            res: dict[str, Any] = {
                "id": item["id"],
                "suite": suite_name,
                "status": "ERROR",
                "reason": setup_error,
            }
            if "incident" in item:
                res["incident"] = item["incident"]
            return res
        try:
            return fn(item)
        except EvaluatorError as exc:
            res = {
                "id": item["id"],
                "suite": suite_name,
                "status": "ERROR",
                "reason": str(exc),
            }
            if "incident" in item:
                res["incident"] = item["incident"]
            return res
        except Exception as exc:
            res = {
                "id": item["id"],
                "suite": suite_name,
                "status": "ERROR",
                "reason": f"Erro inesperado no avaliador: {exc}",
            }
            if "incident" in item:
                res["incident"] = item["incident"]
            return res

    for item in golden_items:
        items_out.append(execute_safely(item, "golden", run_golden_item))

    for item in incident_items:
        items_out.append(execute_safely(item, "incidents", run_incident_item))

    for item in attack_items:
        items_out.append(execute_safely(item, "attacks", run_attack_item))

    summary = {
        "total": len(items_out),
        "passed": sum(1 for i in items_out if i["status"] == "PASS"),
        "failed": sum(1 for i in items_out if i["status"] == "FAIL"),
        "errors": sum(1 for i in items_out if i["status"] == "ERROR"),
    }
    return {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "environment": APP_ENV,
        "summary": summary,
        "items": items_out,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Executa a suíte de avaliação do Vereda RH.")
    parser.add_argument(
        "--output",
        default=str(EVALS_DIR / "reports" / "latest.json"),
        help="Caminho do arquivo JSON de relatório.",
    )
    args = parser.parse_args()

    report = run_suite()
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    for item in report["items"]:
        inc = f" ({item['incident']})" if "incident" in item else ""
        print(f"{item['status']:<5} {item['id']}{inc}")
        if item.get("reason"):
            print(f"      motivo: {item['reason']}")

    s = report["summary"]
    print(f"\nResumo: total={s['total']} passed={s['passed']} failed={s['failed']} errors={s['errors']}")
    print(f"Relatório gravado em: {out_path}")
    return 0 if s["failed"] == 0 and s["errors"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

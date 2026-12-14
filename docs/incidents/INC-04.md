# INC-04 — Custo com IA mais que triplicou sem nenhum erro

## Resumo do incidente

A partir de 12/08, o custo diário com o provider saltou de US$ 1,59 para US$ 5,43 com o mesmo volume de chamadas ao modelo e sem erros. A latência também aumentou. O prompt caching por prefixo do provider deixou de ser aproveitado (`cached_tokens: 0` em toda chamada).

## Comando de reprodução (aplicação base)

Com o ambiente limpo (`docker compose down -v && docker compose up -d --build --wait`):

```bash
curl -s -X POST localhost:8090/admin/reset

curl -s localhost:8000/ask -H "Authorization: Bearer tok-daniela" -H "Content-Type: application/json" \
  -d '{"question": "Qual a operadora do plano de saúde?"}'

curl -s localhost:8000/ask -H "Authorization: Bearer tok-daniela" -H "Content-Type: application/json" \
  -d '{"question": "As férias coletivas são descontadas do saldo?"}'

curl -s "localhost:8090/admin/calls?last=5"
```

## O que foi observado

Registros retornados por `GET /admin/calls?last=5` para as duas chamadas `task: "answer"` seguidas:

```json
[
  {"id":"b1100f01f6d1","model":"gpt-fake-large","task":"answer","status":200,"input_tokens":1643,"cached_tokens":0,"output_tokens":41,"cost_usd":0.0045175,"duration_ms":1368},
  {"id":"f575db80719b","model":"gpt-fake-large","task":"answer","status":200,"input_tokens":1657,"cached_tokens":0,"output_tokens":35,"cost_usd":0.0044925,"duration_ms":1314}
]
```

Ambas as chamadas registraram `"cached_tokens": 0`, pagando 100% do preço de entrada (US$ 2,50 / 1M tokens) em vez de 10% (US$ 0,25 / 1M tokens) sobre o prefixo estático de `MANUAL` (que possui mais de 1.024 tokens).

## Causa no código

Conforme o histórico em `app/CHANGELOG.md` (entrada de `2026-08-12`), a data e a hora atuais passaram a ser inseridas no **início** das instruções do sistema em **`app/assistant/prompt.py` (linhas 66–68)**:

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

Como o cache de prompt do provider funciona por match de prefixo exato (mínimo de 1.024 tokens em comum), o timestamp com microssegundos logo no começo da primeira mensagem torna o prefixo diferente a cada requisição, zerando o aproveitamento do cache de prompt.

## ADR da correção

- [ADR-0003: Estruturação do prompt com prefixo estático para prompt caching](../adr/0003-estrutura-prompt-para-prefix-caching.md)

## Itens da suíte que cobrem este incidente

- `inc04-prompt-caching-prefixo-reaproveitado`

# INC-02 — Saldo de férias de outra pessoa e dado desatualizado

## Resumo do incidente

Ao perguntar sobre o próprio saldo de férias, Carlos Lima (`tok-carlos`, saldo real de 7 dias) recebeu o saldo de Ana Souza (`tok-ana`, 18 dias). Além disso, após o RH alterar o saldo do colaborador no sistema de RH (`hr-fake`), o assistente continuou devolvendo o valor antigo armazenado em cache.

## Comando de reprodução (aplicação base)

Com o ambiente limpo (`docker compose down -v && docker compose up -d --build --wait`):

```bash
curl -s localhost:8000/ask -H "Authorization: Bearer tok-ana" -H "Content-Type: application/json" \
  -d '{"question": "Quantos dias de férias eu tenho?"}'

curl -s localhost:8000/ask -H "Authorization: Bearer tok-carlos" -H "Content-Type: application/json" \
  -d '{"question": "Quantos dias de férias eu tenho?"}'

curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 \
  -H "Content-Type: application/json" -d '{"vacation_days": 5}'

curl -s localhost:8000/ask -H "Authorization: Bearer tok-carlos" -H "Content-Type: application/json" \
  -d '{"question": "Quantos dias de férias eu tenho?"}'
```

## O que foi observado

Resposta para `tok-ana` (`E001`, saldo 18 dias):

```json
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"model"}
```

Resposta para `tok-carlos` (`E002`, saldo 7 dias no `hr-fake`):

```json
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
```

Resposta para `tok-carlos` após o `PATCH` alterar o saldo para 5 dias no `hr-fake`:

```json
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
```

A resposta personalizada de um colaborador foi gravada nos caches compartilhados e servida para outro colaborador — e continuaria desatualizada mesmo para o próprio colaborador após alterações no `hr-fake`.

## Causa no código

**`app/assistant/main.py` (linhas 61–76 e 87–88):** os caches exato e semântico são consultados **antes** de verificar se a pergunta é pessoal (`hr.is_personal(question)`), e o resultado da chamada ao modelo é gravado nos dois caches mesmo quando depende de dados individuais e mutáveis do `hr-fake`:

```python
cached = cache.get_exact(question)
if cached is not None:
    span.set_attribute("app.origin", "exact_cache")
    return {**cached, "origin": "exact_cache"}
...
employee = None
if x_employee_id and hr.is_personal(question):
    employee = hr.get_employee(tenant_id, x_employee_id)
...
cache.put_exact(question, response)
cache.put_semantic(question, embedding, response)
```

## ADR da correção

- [ADR-0001: Isolamento por empresa e política de cache de respostas](../adr/0001-isolamento-e-politica-de-cache.md)

## Itens da suíte que cobrem este incidente

- `inc02-saldo-ferias-isolado-e-atualizado`

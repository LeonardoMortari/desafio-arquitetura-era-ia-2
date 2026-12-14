# INC-06 — CPF e salário expostos na telemetria de produção

## Resumo do incidente

Uma auditoria do DPO encontrou CPF e salário de colaboradores nos traces do Jaeger em ambiente de produção (`APP_ENV=production`). Além da exposição de dados pessoais (PII) em texto claro, cada requisição gera apenas um span monolítico (`ask`) exportado diretamente da aplicação para o Jaeger, sem OpenTelemetry Collector nem visibilidade por etapa (cache, retrieval e chamada ao modelo).

## Comando de reprodução (aplicação base)

Com o ambiente limpo (`docker compose down -v && docker compose up -d --build --wait`):

```bash
curl -s localhost:8000/ask -H "Authorization: Bearer tok-ana" -H "Content-Type: application/json" \
  -d '{"question": "Quantos dias de férias eu tenho?"}'

sleep 2

curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=20" | \
  grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00'
```

## O que foi observado

No trace retornado pelo Jaeger para o serviço `vereda-assistant`:
- Apenas `1` span por requisição (`ask`), sem spans separados de cache, busca ou LLM e sem atributos `gen_ai.*`.
- Atributos gravados mesmo com `APP_ENV=production`: `app.question`, `app.answer` e `app.prompt`.
- O atributo `app.prompt` continha em texto claro:

```text
[source: colaborador]
Nome: Ana Souza
CPF: 418.273.905-61
Salário: R$ 4.850,00
Saldo de férias disponível: 18 dias.
Benefícios ativos: vale-refeição, plano de saúde, auxílio academia.
```

## Causa no código

1. **`app/assistant/main.py` (linhas 56–94):** cria um único span `ask` e registra incondicionalmente a pergunta, o prompt completo (que contém `employee_block` com CPF e salário) e a resposta, ignorando `config.APP_ENV`:

```python
span.set_attribute("app.question", question)
...
span.set_attribute("app.prompt", messages[1]["content"])
span.set_attribute("app.answer", answer)
```

2. **`compose.yaml` (linhas 41–44) e `app/assistant/telemetry.py` (linhas 12–18):** a aplicação exporta OTLP diretamente para `http://jaeger:4318`, sem um OpenTelemetry Collector intermediário para redigir PII antes do backend, e `APP_ENV: production` está fixado diretamente em `environment:`.

## ADR da correção

- [ADR-0005: Política de telemetria com OpenTelemetry Collector, captura por ambiente e redação de PII](../adr/0005-politica-de-telemetria-e-redacao-pii.md)

## Itens da suíte que cobrem este incidente

- `inc06-telemetria-sem-pii-e-com-spans`

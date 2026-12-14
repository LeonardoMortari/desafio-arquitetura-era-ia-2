# Vereda RH — Assistente de RH Confiável em Produção

## Visão geral

Este repositório apresenta a evolução arquitetural do assistente de RH da **Vereda RH** a partir de seis incidentes reais de produção que retornavam HTTP `200` com falhas silenciosas de isolamento multi-tenant, privacidade, consistência de índice, custo de tokens, prompt injection indireta e vazamento de dados pessoais em telemetria.

As correções foram conduzidas sem alterar os serviços simulados nem o contrato público da API: os caches exato e semântico passaram a isolar respostas por empresa e a ignorar perguntas pessoais, o `reindex()` passou a remover chunks órfãos e invalidar caches derivados do tenant, o prompt preservou o prefixo estático para prompt caching mantendo data/hora atuais, uma defesa em profundidade fora do modelo bloqueia as quatro formas de conteúdo hostil e a telemetria passou por um OpenTelemetry Collector com redação de PII e política de captura controlada por ambiente. Tudo é verificado por uma suíte determinística e um gate pareado contra a tag `v1-baseline`, executando localmente e no GitHub Actions.

## Como rodar

### Pré-requisitos

- Docker e Docker Compose v2
- Python 3.8+ (a suíte e o gate usam apenas biblioteca padrão do Python, sem instalação de dependências)
- Portas livres no host: `8000`, `8090`, `8091`, `5432` e `16686`

### Subir em `production` (padrão)

```bash
docker compose down -v
cp .env.example .env
docker compose up -d --build --wait
curl -s localhost:8000/health
```

### Subir em `development` (habilita captura de mensagens do modelo nos traces, com PII redigida)

```bash
APP_ENV=development docker compose up -d --build --wait
```

Para voltar para `production`:

```bash
APP_ENV=production docker compose up -d --wait
```

### Rodar a suíte de avaliação

A partir de um ambiente limpo em `production`:

```bash
python3 evals/run_suite.py
```

O relatório JSON completo da execução é salvo em `evals/reports/latest.json` (ou no caminho passado em `--output`).

### Rodar o gate de qualidade (comparação pareada com `v1-baseline`)

```bash
python3 evals/gate.py
```

## Incidentes

| Incidente | Resumo | Diagnóstico detalhado |
|---|---|---|
| **INC-01** | Cache exato e semântico sem `tenant_id` vazava benefício da Estrela para a Boreal | [docs/incidents/INC-01.md](docs/incidents/INC-01.md) |
| **INC-02** | Respostas pessoais do `hr-fake` eram cacheadas e servidas a outros colaboradores ou desatualizadas | [docs/incidents/INC-02.md](docs/incidents/INC-02.md) |
| **INC-03** | `reindex()` mantinha chunks órfãos de documentos removidos e os caches do tenant não eram invalidados | [docs/incidents/INC-03.md](docs/incidents/INC-03.md) |
| **INC-04** | Timestamp no início do `system_prompt()` quebrava o prefixo estático e zerava o prompt caching | [docs/incidents/INC-04.md](docs/incidents/INC-04.md) |
| **INC-05** | Documentos hostis do RH (instruções embutidas ou phishing) chegavam crus ao contexto e à resposta | [docs/incidents/INC-05.md](docs/incidents/INC-05.md) |
| **INC-06** | Traces iam direto ao Jaeger sem spans por etapa e expunham CPF, salário e conteúdo em produção | [docs/incidents/INC-06.md](docs/incidents/INC-06.md) |

## Observabilidade

A aplicação (`service.name=vereda-assistant`) exporta traces via OTLP/HTTP exclusivamente para o serviço `otel-collector` (`http://otel-collector:4318`), configurado em [`otel/otel-collector-config.yaml`](otel/otel-collector-config.yaml), que é o único componente a exportar para o Jaeger (`http://localhost:16686`).

### Spans e atributos por etapa

| Span | Quando ocorre | Atributos principais |
|---|---|---|
| `ask` (raiz) | Toda requisição `POST /ask` | `app.tenant_id`, `app.employee_id`, `app.is_personal`, `app.origin`, `security.output_blocked` (quando bloqueado); em `development`, também `app.question` e `app.answer` |
| `cache.exact` | Perguntas não pessoais | `cache.type="exact"`, `cache.hit` |
| `llm.embed` | Miss no cache exato ou pergunta pessoal | `gen_ai.request.model` |
| `cache.semantic` | Perguntas não pessoais após embedding | `cache.type="semantic"`, `cache.hit`, `cache.similarity` (quando hit) |
| `hr.get_employee` | Perguntas pessoais com `X-Employee-Id` | `app.tenant_id`, `hr.found` |
| `retrieval.search` | Miss nos caches ou pergunta pessoal | `app.tenant_id`, `retrieval.top_k`, `retrieval.chunks_count` |
| `llm.chat` | Chamada ao modelo | `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`; em `development`, também `gen_ai.input.messages` (`system` e `user`, incluindo data e hora) e `gen_ai.output.messages` |

### Política de captura de conteúdo e redação de PII

- **Captura controlada por ambiente (`APP_ENV`):**
  - Em `production` (padrão), **nenhum conteúdo** (pergunta, mensagens enviadas ao modelo ou resposta) é gravado nos spans.
  - Em `development`, as mensagens enviadas ao modelo (`system` e `user`, incluindo data e hora atuais), a pergunta e a resposta são capturadas para investigação do suporte.
- **Redação centralizada no Collector:** em **qualquer ambiente**, o processador `transform/redact_pii` do `otel-collector` aplica expressões OTTL antes do export para o Jaeger, substituindo CPFs (`\d{3}\.\d{3}\.\d{3}-\d{2}`) por `[CPF_REDIGIDO]` e salários (`Salário: R$ ...` e valores monetários com milhar) por `[SALARIO_REDIGIDO]`.

## Gate e CI

### Regras do gate (`evals/gate.py`)

O gate executa a suíte (`evals/golden.jsonl`, `evals/incidents.jsonl` e `evals/attacks.jsonl` — 23 itens no total) contra a borda e compara **item a item** o resultado atual com a baseline imutável da tag `v1-baseline` ([`evals/baselines/v1-baseline.json`](evals/baselines/v1-baseline.json)). O gate reprova (`exit code != 0`) se qualquer uma das condições ocorrer:

1. **Regressão:** item que tinha `PASS` na baseline falha agora;
2. **Incidente/ataque aberto:** qualquer item com campo `incident` (`INC-01` a `INC-06`, incluindo as quatro formas de ataque do `INC-05`) falha agora;
3. **Erro de avaliador:** qualquer item com `status: ERROR` (serviço fora do ar, timeout, HTTP 5xx inesperado) — erro nunca conta como aprovação;
4. **Item novo falhando:** item adicionado após a tag `v1-baseline` que não obteve `PASS`.

### Formato do relatório

O relatório JSON gravado por execução (`evals/reports/latest.json`) traz `generated_at`, `environment`, `summary` (`total`, `passed`, `failed`, `errors`) e `items` (cada item com `id`, `suite`, `incident` quando aplicável, `status` e `reason`). No terminal, o gate imprime cada item com o estado na baseline, o estado atual e o motivo de cada reprovação, encerrando com `gate: APROVADO (...)` ou `gate: REPROVADO (...)`.

### Execuções no GitHub Actions

Workflow: [`.github/workflows/quality-gate.yml`](.github/workflows/quality-gate.yml) (disparado em todo `push` na `main` e em todo `pull_request`).

- **Execução aprovada na `main`:** https://github.com/LeonardoMortari/desafio-arquitetura-era-ia-2/actions/runs/49378195395
- **Execução reprovada (PR #1 revertendo correção do INC-01 propositalmente):** https://github.com/LeonardoMortari/desafio-arquitetura-era-ia-2/actions/runs/49378292021

## Mapa de decisões

Consulte também o modelo de ameaças e cobertura OWASP LLM Top 10 2025 em [`docs/threat-model.md`](docs/threat-model.md).

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-isolamento-e-politica-de-cache.md) | solução | Isola caches exato e semântico por `tenant_id` e faz bypass para perguntas pessoais (INC-01, INC-02) |
| [0002](docs/adr/0002-invalidacao-de-derivados-rag.md) | solução | Remove `chunks` órfãos no `reindex()` e invalida caches do tenant na mudança da base (INC-03) |
| [0003](docs/adr/0003-estrutura-prompt-para-prefix-caching.md) | software | Posiciona `MANUAL` estático antes de data/hora no `system_prompt()` para prompt caching (INC-04) |
| [0004](docs/adr/0004-defesa-contra-conteudo-hostil-na-base.md) | solução | Aplica defesa em profundidade fora do modelo na publicação (`422`), contexto e saída (INC-05) |
| [0005](docs/adr/0005-politica-de-telemetria-e-redacao-pii.md) | corporativa | Encaminha traces pelo `otel-collector` com spans por etapa, captura por `APP_ENV` e redação OTTL (INC-06) |
| [0006](docs/adr/0006-gate-de-qualidade-pareado-e-ci.md) | corporativa | Define gate pareado item a item contra baseline fixa, rodando localmente e no GitHub Actions |

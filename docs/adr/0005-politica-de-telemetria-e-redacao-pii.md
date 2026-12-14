# 0005. Encaminhar telemetria por OpenTelemetry Collector com spans por etapa, captura por ambiente e redação de PII

- Status: aceita
- Data: 2026-12-14
- Nível: corporativa

## Contexto

No **INC-06**, a auditoria do DPO encontrou CPF e salário de colaboradores nos traces do Jaeger em produção (`APP_ENV=production`). Ao mesmo tempo, o suporte precisava investigar o contexto enviado ao modelo em ambiente de desenvolvimento, e a engenharia não tinha visibilidade por etapa (cada `/ask` gerava apenas um span monolítico `ask`, sem convenções semânticas GenAI e exportando diretamente da aplicação para o Jaeger).

Trata-se de uma decisão **corporativa**: a separação entre instrumentação neutra, política de captura por ambiente e barreira centralizada de redação no Collector aplica-se a todos os serviços com IA da Vereda RH, independentemente do backend de traces escolhido.

## Opções consideradas

1. **Redigir PII apenas no código Python da aplicação e continuar exportando direto ao Jaeger.** Mantém o destino acoplado à aplicação e deixa o sistema vulnerável se qualquer desenvolvedor registrar um atributo novo com dado pessoal por engano.
2. **Desligar traces completamente em produção.** Elimina o vazamento, mas deixa produção às cegas para latência, taxa de cache, consumo de tokens e aproveitamento do prompt caching.
3. **Inserir `otel-collector` como ponto único de saída, instrumentar spans por etapa com GenAI semantic conventions, controlar captura de conteúdo via `APP_ENV` e aplicar redação OTTL obrigatória no Collector.** Concilia observabilidade operacional em produção, depuração em desenvolvimento e garantia centralizada contra vazamento de PII.

## Decisão

Adotamos a **opção 3**:

- **Collector intermediário:** adicionamos o serviço `otel-collector` (`otel/opentelemetry-collector-contrib:0.120.0`) em `compose.yaml` com configuração versionada em `otel/otel-collector-config.yaml`. A aplicação exporta exclusivamente para `http://otel-collector:4318`, e apenas o Collector exporta para o Jaeger (`http://jaeger:4318`).
- **Redação de PII no Collector (em qualquer ambiente):** o processador `transform/redact_pii` aplica `replace_all_patterns` (OTTL) em atributos de spans e span events para mascarar CPFs (`\d{3}\.\d{3}\.\d{3}-\d{2}` → `[CPF_REDIGIDO]`) e salários (`Salário: R$ ...` e valores monetários com separador de milhar → `[SALARIO_REDIGIDO]`).
- **Política de captura controlada por `APP_ENV`:** em `compose.yaml`, `APP_ENV: ${APP_ENV:-production}` permite alternar ambiente de forma única (`config.CAPTURE_CONTENT = APP_ENV.lower() == "development"`). Em `production`, nenhum conteúdo (pergunta, mensagens do modelo ou resposta) entra nos traces; em `development`, `gen_ai.input.messages` (`system` e `user`, incluindo data e hora), `gen_ai.output.messages`, `app.question` e `app.answer` são capturados (e chegam ao Jaeger já redigidos pelo Collector).
- **Spans por etapa e GenAI semantic conventions:** o trace de `/ask` gera o span raiz `ask` (com `app.tenant_id` e `app.origin`) e spans filhos por etapa (`cache.exact`, `llm.embed`, `cache.semantic`, `hr.get_employee`, `retrieval.search`, `llm.chat`), com `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` e `gen_ai.usage.cache_read.input_tokens` no span `llm.chat`.

## Consequências

- **Positivas:** zero exposição de CPF e salário no Jaeger tanto em `production` quanto em `development`; produção sem dados textuais de conversas; visibilidade granular de latência, cache hits e prompt caching; backend de traces (Jaeger) passa a ser substituível sem alterar a aplicação.
- **Negativas / Trade-offs:** adiciona um container de infraestrutura (`otel-collector`) e exige cuidado com sintaxe OTTL/regex ao evoluir regras de redação.
- **Operação:** falhas de configuração do Collector são diagnosticadas via `docker compose logs otel-collector`.

## Evidência

- Incidente coberto: `INC-06`.
- Item da suíte: `inc06-telemetria-sem-pii-e-com-spans`.
- Verificação direta: `docker compose config` confirma `otel-collector` e `OTEL_EXPORTER_OTLP_ENDPOINT: http://otel-collector:4318`; consulta à API do Jaeger (`localhost:16686/api/traces?service=vereda-assistant&limit=500`) retorna `0` ocorrências de CPF e salários em ambos os ambientes e `0` ocorrências do texto da pergunta em `production`, exibindo `gen_ai.input.messages` (com data/hora e PII redigida) em `development`.

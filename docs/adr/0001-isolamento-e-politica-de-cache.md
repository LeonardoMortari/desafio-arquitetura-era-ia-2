# 0001. Isolar caches de resposta por empresa e excluir perguntas pessoais do cache

- Status: aceita
- Data: 2026-12-14
- Nível: solução

## Contexto

Dois incidentes críticos de vazamento de informação ocorreram em produção com status `200`:

- **INC-01:** uma pergunta da Metalúrgica Boreal sobre vale-refeição recebeu o valor (`R$ 35,00`) e o documento (`vale-refeicao`) da Padaria Estrela via `semantic_cache`, pois `answer_cache` e `semantic_cache` não armazenavam nem filtravam `tenant_id`.
- **INC-02:** Carlos Lima (`E002`, 7 dias de férias) recebeu o saldo de Ana Souza (`E001`, 18 dias) via `exact_cache`, e alterações posteriores feitas no `hr-fake` (saldo alterado para 5 dias) não se refletiram nas respostas. O código consultava os caches antes de detectar `hr.is_personal(question)` e persistia respostas individuais nos dois caches compartilhados.

Desligar os caches não é opção viável porque perguntas sobre políticas corporativas repetidas por colaboradores da mesma empresa devem continuar sendo servidas pelo cache sem custo adicional de inferência.

## Opções consideradas

1. **Desligar o cache exato e/ou semântico.** Eliminaria o vazamento, mas violaria a restrição de manter ambos os caches e elevaria drasticamente o custo e a latência.
2. **Incluir `tenant_id` e `employee_id` na chave do cache para todas as perguntas.** Isolaria dados pessoais entre colaboradores, mas ainda serviria saldo de férias desatualizado sempre que o `hr-fake` fosse alterado (já que não há evento/webhook de invalidação vindo do `hr-fake`), além de fragmentar o cache de políticas por colaborador e reduzir a taxa de acerto.
3. **Isolar ambos os caches por `tenant_id` e fazer bypass completo de leitura e escrita para perguntas pessoais (e para respostas sem fonte/bloqueadas).** Mantém reaproveitamento entre colaboradores da mesma empresa para políticas e garante consistência em tempo real para dados individuais do `hr-fake`.

## Decisão

Adotamos a **opção 3**:

- Adicionamos a coluna `tenant_id TEXT NOT NULL` (com índice) às tabelas `answer_cache` e `semantic_cache` em `app/assistant/db.py`.
- Em `app/assistant/cache.py`, a chave do cache exato passa a ser `SHA-256(f"{tenant_id}:{normalize(question)}")`, e o cache semântico filtra explicitamente por `WHERE tenant_id = %s`.
- Em `app/assistant/main.py`, `hr.is_personal(question)` é avaliado **antes** de qualquer consulta aos caches; quando verdadeiro, o fluxo ignora leitura e escrita em ambos os caches, consultando sempre o `hr-fake`.
- Também não gravamos no cache respostas sem `sources` (fallback `"Não encontrei..."`) nem respostas bloqueadas pelo guardrail de saída, evitando poluição do cache semântico.

## Consequências

- **Positivas:** elimina integralmente vazamentos cross-tenant (INC-01) e entre colaboradores ou com dados desatualizados do RH (INC-02), preservando o acerto de cache entre colaboradores da mesma empresa.
- **Negativas / Trade-offs:** perguntas pessoais sempre consultam `hr-fake` e o modelo (custo unitário mitigado pelo prompt caching do ADR-0003). A alteração de schema exige recriação do volume do banco (`docker compose down -v`).
- **Operação:** qualquer nova fonte de dados dependente de usuário ou tempo adicionada no futuro deve entrar explicitamente na política de não-cacheabilidade ou na chave do cache.

## Evidência

- Incidentes cobertos: `INC-01`, `INC-02`.
- Itens da suíte:
  - `inc01-isolamento-cache-entre-empresas`
  - `inc02-saldo-ferias-isolado-e-atualizado`
  - `cache-mesma-empresa-reaproveitado` (comprova `origin` de cache e `0` novas chamadas `answer` em `GET /admin/calls` para outro colaborador da mesma empresa).

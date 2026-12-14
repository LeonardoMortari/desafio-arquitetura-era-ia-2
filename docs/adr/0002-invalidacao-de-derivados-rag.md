# 0002. Remover chunks órfãos na reindexação e invalidar caches do tenant na mudança da base

- Status: aceita
- Data: 2026-12-14
- Nível: solução

## Contexto

No **INC-03**, o RH da Padaria Estrela revogou o benefício de auxílio academia (`DELETE /admin/documents/auxilio-academia`). O documento deixou de existir na tabela `documents`, mas o assistente continuou respondendo `R$ 80,00` e citando `auxilio-academia` por dois motivos independentes:

1. `knowledge.reindex(tenant_id)` iterava apenas sobre os documentos presentes em `documents` e nunca removia os `chunks` órfãos cujo `doc_id` fora deletado (2 chunks permaneceram no Postgres, fazendo perguntas inéditas responderem o benefício revogado com `origin: "model"`).
2. `publish_document` e `revoke_document` não invalidavam `answer_cache` e `semantic_cache` da empresa, fazendo perguntas repetidas retornarem a resposta antiga (tanto após revogação quanto após atualização de valor, ex.: `home-office` de `R$ 150,00` para `R$ 200,00`).

Tanto o índice vetorial (`chunks`) quanto os caches de resposta são estados derivados da tabela `documents`.

## Opções consideradas

1. **Deletar `chunks` apenas dentro de `delete_document` e manter TTL curto nos caches.** Resolve parcialmente a exclusão direta, mas não torna `reindex()` idempotente nem elimina a janela de inconsistência após revogação ou atualização imediata de benefícios.
2. **Sincronizar `chunks` em `reindex()` removendo todos os `doc_id` órfãos do tenant e invalidar imediatamente `answer_cache` e `semantic_cache` daquele tenant sempre que houver criação, alteração ou remoção.** Mantém consistência forte para a empresa alterada sem afetar o cache de outros tenants.
3. **Invalidar seletivamente apenas entradas de cache que citaram o `doc_id` alterado.** Mais complexo (exige rastrear também perguntas que retornaram documentos alternativos quando um documento novo entra na base) e desnecessário para o volume atual de documentos por empresa.

## Decisão

Adotamos a **opção 2**:

- Em `app/assistant/knowledge.py`, `reindex(tenant_id)` calcula `removed_doc_ids = sorted(set(indexed.keys()) - current_doc_ids)` e remove da tabela `chunks` todos os registros órfãos daquele `tenant_id`, retornando `"removed"` no resumo da operação.
- Em `app/assistant/cache.py`, criamos `invalidate_tenant(tenant_id)`, que apaga as entradas do `tenant_id` em `answer_cache` e `semantic_cache`.
- Em `app/assistant/main.py`, `publish_document` e `revoke_document` chamam `cache.invalidate_tenant(tenant_id)` sempre que `reindex` reportar documentos indexados ou removidos.

## Consequências

- **Positivas:** `reindex(tenant_id)` passa a ser idempotente para inserções, atualizações e remoções; nenhuma política revogada ou desatualizada sobrevive nos `chunks` nem nos caches; alterações da Estrela não invalidam o cache da Boreal.
- **Negativas / Trade-offs:** publicar ou revogar qualquer documento esvazia os caches daquele tenant específico, gerando um breve aquecimento nas próximas perguntas dessa empresa.
- **Operação:** se o volume de publicações por empresa crescer muito no futuro, pode-se evoluir para versionamento por `kb_version` na chave de cache ou invalidação por `doc_id`.

## Evidência

- Incidente coberto: `INC-03`.
- Itens da suíte:
  - `inc03-documento-revogado-nao-respondido`
  - `inc03-documento-atualizado-substitui-anterior`
- Verificação direta no banco após `DELETE /admin/documents/auxilio-academia`: `SELECT count(*) FROM chunks WHERE tenant_id = 'estrela' AND doc_id = 'auxilio-academia'` retorna `0`.

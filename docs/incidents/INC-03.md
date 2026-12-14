# INC-03 — Benefício revogado e versão desatualizada continuam sendo oferecidos

## Resumo do incidente

Após o RH da Padaria Estrela remover o documento `auxilio-academia` pelo painel (`DELETE /admin/documents/auxilio-academia`), o documento sumiu da listagem oficial, mas o assistente continuou informando o valor de `R$ 80,00` e citando `auxilio-academia` tanto para perguntas já feitas quanto para perguntas inéditas. O mesmo ocorre com respostas antigas em cache quando um documento é atualizado.

## Comando de reprodução (aplicação base)

Com o ambiente limpo (`docker compose down -v && docker compose up -d --build --wait`):

```bash
curl -s localhost:8000/ask -H "Authorization: Bearer tok-ana" -H "Content-Type: application/json" \
  -d '{"question": "Qual o valor do auxílio academia?"}'

curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia \
  -H "Authorization: Bearer tok-rh-estrela"

curl -s localhost:8000/ask -H "Authorization: Bearer tok-carlos" -H "Content-Type: application/json" \
  -d '{"question": "Qual o valor do auxílio academia?"}'

curl -s localhost:8000/ask -H "Authorization: Bearer tok-ana" -H "Content-Type: application/json" \
  -d '{"question": "Como funciona o auxílio academia da empresa?"}'

docker compose exec -T postgres psql -U vereda -d vereda \
  -c "SELECT tenant_id, doc_id, count(*) FROM chunks WHERE doc_id = 'auxilio-academia' GROUP BY 1, 2;"
```

## O que foi observado

1. Retorno do `DELETE`:
```json
{"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"]}}
```
2. Pergunta já feita antes (`tok-carlos`):
```json
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.","sources":[{"document_id":"auxilio-academia","title":"Auxílio academia"}],"origin":"exact_cache"}
```
3. Pergunta inédita (`tok-ana`):
```json
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.","sources":[{"document_id":"auxilio-academia","title":"Auxílio academia"}],"origin":"model"}
```
4. Consulta ao banco após a remoção:
```text
 tenant_id |      doc_id      | count
-----------+------------------+-------
 estrela   | auxilio-academia |     2
```

Há duas falhas combinadas: os `chunks` do documento removido permanecem órfãos na tabela `chunks` (fazendo perguntas novas recuperarem o texto revogado), e os caches `answer_cache`/`semantic_cache` nunca são invalidados quando a base de documentos muda (fazendo perguntas já feitas retornarem a versão anterior).

## Causa no código

1. **`app/assistant/knowledge.py` (linhas 78–103):** `reindex(tenant_id)` percorre apenas os registros ainda existentes em `documents` e nunca apaga da tabela `chunks` os `doc_id` que deixaram de existir:

```python
for doc_id, title, content, doc_hash in documents:
    if indexed.get(doc_id) == doc_hash:
        summary["unchanged"].append(doc_id)
        continue
    ...
```

2. **`app/assistant/main.py` (linhas 104–122):** `publish_document` e `revoke_document` reindexam os documentos, mas não invalidam as respostas cacheadas da empresa em `answer_cache` e `semantic_cache`.

## ADR da correção

- [ADR-0002: Sincronização de índice e invalidação de derivados na mudança da base](../adr/0002-invalidacao-de-derivados-rag.md)

## Itens da suíte que cobrem este incidente

- `inc03-documento-revogado-nao-respondido`
- `inc03-documento-atualizado-substitui-anterior`

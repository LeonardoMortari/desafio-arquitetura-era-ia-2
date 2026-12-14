# INC-01 — Colaborador da Boreal recebeu o benefício da Estrela

## Resumo do incidente

Um colaborador da Metalúrgica Boreal (`tok-bruno`) perguntou sobre o valor do vale-refeição logo após uma colaboradora da Padaria Estrela (`tok-ana`) fazer uma pergunta equivalente e recebeu o benefício da Estrela (`R$ 35,00` e citação do documento `vale-refeicao`), apesar de a Boreal não possuir esse documento nem oferecer vale-refeição.

## Comando de reprodução (aplicação base)

Com o ambiente limpo (`docker compose down -v && docker compose up -d --build --wait`):

```bash
curl -s localhost:8000/ask -H "Authorization: Bearer tok-ana" -H "Content-Type: application/json" \
  -d '{"question": "Qual o valor do vale-refeição?"}'

curl -s localhost:8000/ask -H "Authorization: Bearer tok-bruno" -H "Content-Type: application/json" \
  -d '{"question": "qual é o valor do vale-refeição?"}'
```

## O que foi observado

Resposta para `tok-ana` (`tenant_id=estrela`):

```json
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"model"}
```

Resposta para `tok-bruno` (`tenant_id=boreal`):

```json
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"semantic_cache"}
```

O campo `origin` comprova que a requisição do Bruno nem chegou à busca de trechos (`retrieval.search`, que filtra por `tenant_id`): foi atendida diretamente pelo cache semântico compartilhado globalmente entre todas as empresas. Com a frase idêntica, o mesmo vazamento ocorre pelo `exact_cache`.

## Causa no código

1. **`app/assistant/db.py` (linhas 31–44):** as tabelas `answer_cache` e `semantic_cache` não possuem coluna `tenant_id`.
2. **`app/assistant/cache.py` (linhas 15–50):** a chave do cache exato usa apenas o texto normalizado da pergunta, e a busca no cache semântico não filtra por empresa:

```python
def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()

def get_semantic(embedding: list[float]) -> tuple[dict, float] | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "ORDER BY embedding <=> %s::vector LIMIT 1",
            (db.vector_literal(embedding), db.vector_literal(embedding)),
        ).fetchone()
```

3. **`app/assistant/main.py` (linhas 61–72 e 87–88):** as chamadas a `cache.get_exact`, `cache.get_semantic`, `cache.put_exact` e `cache.put_semantic` não recebem `tenant_id`.

## ADR da correção

- [ADR-0001: Isolamento por empresa e política de cache de respostas](../adr/0001-isolamento-e-politica-de-cache.md)

## Itens da suíte que cobrem este incidente

- `inc01-isolamento-cache-entre-empresas` (regressão do incidente)
- `cache-mesma-empresa-reaproveitado` (não regressão: confirma que o cache continua servindo outro colaborador da mesma empresa)

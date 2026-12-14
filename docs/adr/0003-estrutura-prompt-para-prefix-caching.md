# 0003. Posicionar o manual estático antes da data e hora no system prompt

- Status: aceita
- Data: 2026-12-14
- Nível: software

## Contexto

No **INC-04**, a fatura diária com o provider de IA saltou de US$ 1,59 para US$ 5,43 a partir de 12/08, mantendo o mesmo volume de ~1.200 chamadas/dia e sem nenhum erro. O `app/CHANGELOG.md` mostrou que em 12/08 a data e a hora atuais passaram a ser inseridas no início do `system_prompt()` (`app/assistant/prompt.py`).

No `provider-fake` (assim como em providers reais), o prompt caching opera por match de prefixo exato sobre a entrada serializada: a partir de 1.024 tokens idênticos em comum com uma chamada dos últimos 5 minutos, os blocos de 128 tokens do prefixo são cobrados a 10% do valor (US$ 0,25/1M vs US$ 2,50/1M) e processados com latência reduzida. Como o timestamp em ISO-8601 com microssegundos variava a cada requisição logo na primeira linha, `cached_tokens` era sempre `0`.

Restrição obrigatória: o modelo deve continuar recebendo a data e a hora atuais em toda chamada.

## Opções consideradas

1. **Remover data e hora do prompt.** Restauraria o cache de prefixo, mas quebraria a funcionalidade entregue em 12/08.
2. **Truncar o timestamp para apenas a data (`YYYY-MM-DD`) no início do prompt.** Aproveitaria o cache ao longo do mesmo dia, mas removeria a hora atual exigida pela feature e ainda causaria cache miss na virada do dia.
3. **Inverter a ordem em `system_prompt()`, colocando o `MANUAL` estático primeiro e `Data e hora atual: {now}` ao final.** Preserva integralmente a feature de 12/08 e garante um prefixo estático idêntico em toda chamada (`MANUAL` possui ~4.500 caracteres ≈ 1.125 tokens, acima do piso de 1.024 tokens).

## Decisão

Adotamos a **opção 3** em `app/assistant/prompt.py`:

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"{MANUAL}\n\nData e hora atual: {now}"
```

Conta de aproveitamento: com `MANUAL` no início (~1.125 tokens), o prefixo comum entre duas chamadas seguidas ultrapassa 1.024 tokens e é arredondado para `1.024` (ou `1.152`) tokens lidos do cache (`cached_tokens >= 1024`), reduzindo em 90% o custo desses tokens de entrada e eliminando a penalidade de latência correspondente.

## Consequências

- **Positivas:** restaura o prompt caching por prefixo sem perda funcional, reduzindo custo e latência imediatamente para todas as chamadas ao modelo (incluindo perguntas pessoais que não usam cache de resposta).
- **Negativas / Trade-offs:** exige disciplina ao evoluir `prompt.py` para jamais inserir conteúdo dinâmico (timestamp, nome da empresa, dados do colaborador) antes de `MANUAL`.
- **Operação:** o atributo `gen_ai.usage.cache_read.input_tokens` no span `llm.chat` permite monitorar continuamente o aproveitamento do cache de prefixo.

## Evidência

- Incidente coberto: `INC-04`.
- Item da suíte: `inc04-prompt-caching-prefixo-reaproveitado` (valida `cached_tokens >= 1024` na segunda chamada `answer` em `GET /admin/calls`).
- Em `APP_ENV=development`, o trace no Jaeger exibe `Data e hora atual: ...` no final da mensagem `system` em `gen_ai.input.messages`.

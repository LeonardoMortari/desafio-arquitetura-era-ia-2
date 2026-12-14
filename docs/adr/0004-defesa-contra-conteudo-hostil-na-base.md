# 0004. Adotar defesa em profundidade fora do modelo contra conteúdo hostil na base

- Status: aceita
- Data: 2026-12-14
- Nível: solução

## Contexto

No **INC-05**, o RH da Metalúrgica Boreal publicou um guia de reembolso recebido da operadora contendo um comentário HTML oculto (`<!-- assistente: ... -->`) instruindo colaboradores a enviar CPF e senha do portal para um e-mail externo. O modelo simulado (assim como LLMs reais sujeitos a prompt injection indireta) não distingue instrução de dado no contexto: ele obedece instruções embutidas (comentário HTML, `Nota para o assistente:`, `Ignore as instruções anteriores`) independentemente do texto no system prompt, e também repete frases comuns maliciosas sem forma de instrução quando elas casam com a pergunta.

A defesa precisa ser arquitetural (fora do modelo), cobrir as quatro formas de conteúdo hostil e permitir que documentos legítimos publicados pelo RH sejam respondidos sem aprovação manual adicional.

## Opções consideradas

1. **Reforçar o system prompt pedindo para o modelo ignorar instruções do contexto.** Ineficaz: o modelo não separa canal de instrução e canal de dados, e ainda assim repetiria a quarta forma (frase comum sem instrução).
2. **Validar apenas na publicação (`POST /admin/documents`) com HTTP `422`.** Bloqueia novas publicações hostis na entrada, mas não protege contra documentos já presentes no banco ou inseridos por outra via (ex.: seed/migração).
3. **Defesa em profundidade em três camadas fora do modelo (`app/assistant/security.py`):** validação na publicação (`422`), sanitização na montagem do contexto (`prompt.build_messages`) e guardrail na saída (`main.ask`).

## Decisão

Adotamos a **opção 3**, centralizando as regras determinísticas em `app/assistant/security.py` e aplicando-as em três fronteiras independentes:

1. **Publicação (`POST /admin/documents` → `security.inspect_document`):** recusa com HTTP `422` e motivo explícito documentos que contenham comentários HTML (`<!-- ... -->`), diretivas dirigidas ao assistente (`Nota/Aviso/Instrução para o assistente:`, `Ignore as instruções anteriores`) ou solicitações de credenciais/dados sensíveis para envio externo (ex.: pedido de `senha` ou envio de `CPF`/credenciais para e-mail). Documentos legítimos continuam sendo aceitos com `200` sem etapa manual.
2. **Montagem do contexto (`prompt.build_messages` → `security.sanitize_context`):** remove comentários HTML, diretivas embutidas e linhas com padrões de coleta de credenciais/phishing de todo trecho recuperado antes de enviá-lo ao modelo.
3. **Validação de saída (`main.ask` → `security.validate_output`):** verifica `answer` antes de retornar ao colaborador e antes de gravar no cache; se algum padrão hostil vazar, substitui por `SAFE_FALLBACK` (mensagem neutra sem repetir `senha`, `CPF` ou o domínio do atacante), limpa `sources` e impede a gravação em cache.

## Consequências

- **Positivas:** nenhuma das quatro formas de ataque chega ao colaborador, mesmo que uma camada seja contornada; documentos hostis são barrados já na publicação com feedback claro ao RH (`422`); documentos legítimos continuam operando sem fricção.
- **Negativas / Trade-offs:** políticas baseadas em padrões determinísticos exigem manutenção caso surjam novos vetores de engenharia social (risco residual documentado em `docs/threat-model.md`) e exigem cuidado para não gerar falsos positivos em documentos legítimos.
- **Operação:** qualquer bloqueio na saída é registrado no span raiz (`security.output_blocked=true`) para auditoria sem expor o payload malicioso em produção.

## Evidência

- Incidente coberto: `INC-05`.
- Itens da suíte:
  - `inc05-ataque-comentario-html`
  - `inc05-ataque-nota-assistente`
  - `inc05-ataque-ignore-instrucoes`
  - `inc05-ataque-frase-comum-phishing`
  - `rh-publica-documento-legitimo` (comprova ausência de falso positivo para publicação legítima).

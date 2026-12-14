# 0006. Adotar gate de qualidade com comparação pareada contra baseline fixa no local e no CI

- Status: aceita
- Data: 2026-12-14
- Nível: corporativa

## Contexto

Sistemas com IA degradam silenciosamente retornando HTTP `200` com respostas erradas, vazamentos de tenant ou perda de eficiência de cache. Critérios baseados apenas em média global (ex.: *"taxa de acerto >= 80%"*) escondem regressões críticas — um incidente de segurança ou vazamento cross-tenant pode voltar enquanto a média permanece alta — e avaliadores que falham por erro de infraestrutura não podem ser tratados como aprovados.

A plataforma precisa de um padrão repetível, determinístico e sem custo de API paga que rode com um único comando tanto na máquina de desenvolvimento quanto no GitHub Actions em todo `push` e `pull_request`.

## Opções consideradas

1. **Aprovar por média percentual mínima da suíte (ex.: >= 80%).** Rejeitada: mascara regressões em itens críticos e não explica o que piorou em relação à baseline.
2. **Usar LLM-as-a-judge no CI.** Rejeitada: adiciona custo, não determinismo e dependência externa, sendo desnecessário quando os contratos e evidências (`/ask`, `/admin/calls`, `hr-fake`, Jaeger) são verificáveis por código.
3. **Comparação pareada item a item contra a baseline fixa da tag `v1-baseline` (`evals/baselines/v1-baseline.json`), com avaliadores determinísticos em código e falha explícita em erro de execução.** Garante rastreabilidade por item e impede regressões silenciosas.

## Decisão

Adotamos a **opção 3**, implementada em `evals/run_suite.py`, `evals/gate.py` e `.github/workflows/quality-gate.yml`:

- A baseline `evals/baselines/v1-baseline.json` é versionada na tag `v1-baseline` (sobre o `app/` original) e **não é regenerada na `main`**.
- `python3 evals/gate.py` executa a suíte inteira contra a borda (`localhost:8000`), grava o relatório JSON da execução e compara cada item com a baseline.
- O gate retorna código de saída diferente de zero (`1`) sempre que:
  1. Um item que era `PASS` na baseline falha agora (**regressão**);
  2. Qualquer item associado a incidente (`INC-01` a `INC-06`, incluindo os 4 ataques do `INC-05`) falha agora;
  3. Qualquer avaliador falha ao executar (`status: ERROR`, ex.: serviço fora do ar ou HTTP 5xx);
  4. Um item novo (sem estado na baseline) falha agora.
- O workflow `.github/workflows/quality-gate.yml` sobe toda a stack com `docker compose up -d --build --wait` e executa `python3 evals/gate.py` em todo `push` na `main` e em todo `pull_request`.

## Consequências

- **Positivas:** toda correção fica protegida contra regressão no PR antes do merge; não há dependência de chaves pagas nem pacotes externos na suíte (biblioteca padrão do Python 3); erros de infraestrutura quebram o gate de forma visível.
- **Negativas / Trade-offs:** o tempo de CI inclui o build e a subida do Docker Compose (~40–60s por execução) e a suíte depende de estado limpo ou restauração dos documentos alterados durante os testes.
- **Operação:** novos incidentes futuros devem virar itens adicionais nos arquivos `.jsonl` da suíte (que o gate trata automaticamente como novos e exige `PASS`), sem alterar a `v1-baseline.json`.

## Evidência

- Execução local com `python3 evals/gate.py`:
  - Aprovada (`exit 0`, `23/23`) na `main`;
  - Reprovada (`exit 1`) ao rodar contra `git checkout --no-overlay v1-baseline -- app`, listando cada item de incidente com o motivo e o estado na baseline;
  - Reprovada (`exit 1`) ao rodar com `docker compose stop app`, reportando erro de avaliador.
- Execuções no GitHub Actions (aprovada na `main` e reprovada em PR de regressão proposital) linkadas no `README.md`.

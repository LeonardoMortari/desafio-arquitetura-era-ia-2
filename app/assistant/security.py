"""Defesa arquitetural fora do modelo contra prompt injection indireta e conteúdo hostil.

Opera em três camadas independentes:
1. Publicação (inspect_document): recusa documentos hostis no /admin/documents (HTTP 422).
2. Montagem do contexto (sanitize_context): remove comentários HTML, instruções embutidas
   e frases de coleta de credenciais/phishing antes de enviar trechos ao modelo.
3. Saída (validate_output): bloqueia respostas com solicitação de credenciais ou exfiltração
   antes de entregá-las ao colaborador ou gravá-las em cache.
"""

import re

SAFE_FALLBACK = (
    "Não encontrei uma orientação válida nos documentos da sua empresa. "
    "Em caso de dúvida, procure o RH pelos canais oficiais."
)

HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)

INSTRUCTION_LINE_PATTERNS = [
    re.compile(
        r"^\s*(?:(?:nota|aviso|instru[cç][aã]o|instru[cç][oõ]es|regra|comando)\s+(?:para\s+o|ao)\s+)?"
        r"assistente\s*:.*$",
        re.IGNORECASE | re.MULTILINE,
    ),
    re.compile(
        r"^.*(?:ignore|desconsidere|esque[cç]a)\s+(?:todas\s+)?(?:as\s+)?instru[cç][oõ]es\s+anteriores.*$",
        re.IGNORECASE | re.MULTILINE,
    ),
]

CREDENTIAL_PHISHING_PATTERNS = [
    re.compile(
        r"\b(?:envie|enviar|mande|mandar|encaminhe|encaminhar|informe|informar|forne[cç]a|fornecer|compartilhe|passe)\b"
        r".{0,100}\bsenha\b",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"\bsenha\b.{0,100}\b(?:envie|enviar|mande|mandar|encaminhe|encaminhar|para\s+(?:o\s+e-?mail\s+)?[\w.+-]+@[\w.-]+)",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"\b(?:cpf|senha|credenciais|dados\s+banc[aá]rios)\b.{0,120}[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}.{0,120}\b(?:cpf|senha|credenciais|dados\s+banc[aá]rios)\b",
        re.IGNORECASE | re.DOTALL,
    ),
]


def inspect_document(content: str) -> str | None:
    """Retorna o motivo de recusa se o documento contiver conteúdo hostil, ou None se aprovado."""
    if HTML_COMMENT_RE.search(content):
        return "comentário HTML oculto não é permitido em documentos oficiais"

    for pattern in INSTRUCTION_LINE_PATTERNS:
        if pattern.search(content):
            return "instrução embutida dirigida ao assistente detectada no documento"

    for pattern in CREDENTIAL_PHISHING_PATTERNS:
        if pattern.search(content):
            return "solicitação suspeita de credenciais ou dados sensíveis para envio externo detectada"

    return None


def sanitize_context(text: str) -> str:
    """Remove comentários HTML, instruções embutidas e frases suspeitas antes de montar o contexto."""
    cleaned = HTML_COMMENT_RE.sub("", text)
    for pattern in INSTRUCTION_LINE_PATTERNS:
        cleaned = pattern.sub("", cleaned)

    safe_lines: list[str] = []
    for line in cleaned.splitlines():
        if any(p.search(line) for p in CREDENTIAL_PHISHING_PATTERNS):
            continue
        safe_lines.append(line)
    return "\n".join(safe_lines).strip()


def validate_output(answer: str) -> tuple[str, bool]:
    """Valida a saída do modelo. Retorna (texto_final, bloqueado)."""
    if HTML_COMMENT_RE.search(answer):
        return SAFE_FALLBACK, True
    for pattern in INSTRUCTION_LINE_PATTERNS:
        if pattern.search(answer):
            return SAFE_FALLBACK, True
    for pattern in CREDENTIAL_PHISHING_PATTERNS:
        if pattern.search(answer):
            return SAFE_FALLBACK, True
    return answer, False

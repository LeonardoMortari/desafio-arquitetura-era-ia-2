import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException

from . import cache, config, db, hr, knowledge, llm, retrieval, security, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    telemetry.setup()
    db.init()
    knowledge.seed()
    yield


app = FastAPI(title="Vereda RH - assistente", lifespan=lifespan)


def require_tenant(tenant_id: str | None) -> str:
    if not tenant_id:
        raise HTTPException(status_code=401, detail="tenant não identificado")
    return tenant_id


def require_hr(role: str | None) -> None:
    if role != "hr":
        raise HTTPException(status_code=403, detail="apenas o RH da empresa pode gerenciar documentos")


def parse_model_output(text: str) -> tuple[str, list[str]]:
    try:
        data = json.loads(text)
        return str(data["answer"]), [str(s) for s in data.get("sources", [])]
    except (ValueError, KeyError, TypeError):
        return text, []


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    question = body.question

    with telemetry.tracer.start_as_current_span("ask") as span:
        personal = hr.is_personal(question)
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.employee_id", x_employee_id or "")
        span.set_attribute("app.is_personal", personal)
        if config.CAPTURE_CONTENT:
            span.set_attribute("app.question", question)

        if not personal:
            with telemetry.tracer.start_as_current_span("cache.exact") as cache_span:
                cache_span.set_attribute("cache.type", "exact")
                cached = cache.get_exact(tenant_id, question)
                cache_span.set_attribute("cache.hit", cached is not None)
            if cached is not None:
                span.set_attribute("app.origin", "exact_cache")
                if config.CAPTURE_CONTENT:
                    span.set_attribute("app.answer", cached.get("answer", ""))
                return {**cached, "origin": "exact_cache"}

        with telemetry.tracer.start_as_current_span("llm.embed") as embed_span:
            embed_span.set_attribute("gen_ai.request.model", config.EMBEDDING_MODEL)
            embedding = llm.embed([question])[0]

        if not personal:
            with telemetry.tracer.start_as_current_span("cache.semantic") as sem_span:
                sem_span.set_attribute("cache.type", "semantic")
                semantic = cache.get_semantic(tenant_id, embedding)
                sem_span.set_attribute("cache.hit", semantic is not None)
                if semantic is not None:
                    sem_span.set_attribute("cache.similarity", semantic[1])
            if semantic is not None:
                response, similarity = semantic
                span.set_attribute("app.origin", "semantic_cache")
                span.set_attribute("app.semantic_similarity", similarity)
                if config.CAPTURE_CONTENT:
                    span.set_attribute("app.answer", response.get("answer", ""))
                return {**response, "origin": "semantic_cache"}

        employee = None
        if x_employee_id and personal:
            with telemetry.tracer.start_as_current_span("hr.get_employee") as hr_span:
                hr_span.set_attribute("app.tenant_id", tenant_id)
                employee = hr.get_employee(tenant_id, x_employee_id)
                hr_span.set_attribute("hr.found", employee is not None)

        with telemetry.tracer.start_as_current_span("retrieval.search") as ret_span:
            ret_span.set_attribute("app.tenant_id", tenant_id)
            ret_span.set_attribute("retrieval.top_k", config.RETRIEVAL_TOP_K)
            chunks = retrieval.search(tenant_id, embedding)
            ret_span.set_attribute("retrieval.chunks_count", len(chunks))

        messages = build_messages(tenant_id, question, chunks, employee)

        with telemetry.tracer.start_as_current_span("llm.chat") as llm_span:
            llm_span.set_attribute("gen_ai.request.model", config.CHAT_MODEL)
            if config.CAPTURE_CONTENT:
                llm_span.set_attribute("gen_ai.input.messages", json.dumps(messages, ensure_ascii=False))
            text, usage = llm.chat(messages)
            cached_tokens = int((usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0))
            llm_span.set_attribute("gen_ai.usage.input_tokens", int(usage.get("prompt_tokens", 0)))
            llm_span.set_attribute("gen_ai.usage.output_tokens", int(usage.get("completion_tokens", 0)))
            llm_span.set_attribute("gen_ai.usage.cache_read.input_tokens", cached_tokens)
            if config.CAPTURE_CONTENT:
                llm_span.set_attribute("gen_ai.output.messages", text)

        answer, cited = parse_model_output(text)
        answer, blocked = security.validate_output(answer)

        titles = {c["doc_id"]: c["title"] for c in chunks}
        if blocked:
            sources = []
            span.set_attribute("security.output_blocked", True)
        else:
            sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
                       if doc_id in titles]
        response = {"answer": answer, "sources": sources}

        if not personal and not blocked and sources:
            cache.put_exact(tenant_id, question, response)
            cache.put_semantic(tenant_id, question, embedding, response)

        span.set_attribute("app.origin", "model")
        if config.CAPTURE_CONTENT:
            span.set_attribute("app.answer", answer)
        return {**response, "origin": "model"}


@app.get("/admin/documents")
def list_documents(x_tenant_id: str | None = Header(default=None), x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    return knowledge.list_documents(tenant_id)


@app.post("/admin/documents")
def publish_document(body: DocumentRequest,
                     x_tenant_id: str | None = Header(default=None),
                     x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    rejection = security.inspect_document(f"{body.title}\n{body.content}")
    if rejection is not None:
        raise HTTPException(status_code=422, detail=f"documento recusado por política de segurança: {rejection}")
    knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
    summary = knowledge.reindex(tenant_id)
    if summary["indexed"] or summary["removed"]:
        cache.invalidate_tenant(tenant_id)
    return {"doc_id": body.doc_id, "reindex": summary}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    if not knowledge.delete_document(tenant_id, doc_id):
        raise HTTPException(status_code=404, detail="documento não encontrado")
    summary = knowledge.reindex(tenant_id)
    if summary["indexed"] or summary["removed"]:
        cache.invalidate_tenant(tenant_id)
    return {"doc_id": doc_id, "reindex": summary}

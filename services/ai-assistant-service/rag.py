"""RAG: text extraction, token chunking with overlap, Qdrant storage, retrieval, answer validation."""
import datetime as dt
import io
import json
import logging
import uuid
from string import Template

import tiktoken
from pydantic import BaseModel, Field, ValidationError
from qdrant_client import QdrantClient, models

import config
from llm import embed

log = logging.getLogger("rag")
ENC = tiktoken.get_encoding("cl100k_base")
NAMESPACE = uuid.UUID("5b1f8a7e-3c2d-4f6a-9b8c-1d2e3f4a5b6c")
qdrant = QdrantClient(url=config.QDRANT_URL, timeout=30)


# ---------- ingestion ----------
def extract_pages(name: str, data: bytes) -> list[tuple[int, str]]:
    ext = name.lower().rsplit(".", 1)[-1]
    if ext == "pdf":
        import pypdf
        return [(i + 1, p.extract_text() or "") for i, p in enumerate(pypdf.PdfReader(io.BytesIO(data)).pages)]
    if ext == "docx":
        import docx
        # shortcut: .docx has no stored page numbers, so all text is page 1; use PDF where page cites matter
        return [(1, "\n".join(p.text for p in docx.Document(io.BytesIO(data)).paragraphs))]
    text = data.decode("utf-8", errors="replace")
    return [(i + 1, t) for i, t in enumerate(text.split("\f"))]  # form feed = page break in .txt


def chunk_text(text: str, size: int, overlap: int) -> list[str]:
    if not 0 <= overlap < size:
        raise ValueError("overlap must be >= 0 and < chunk size")
    tokens, step, chunks = ENC.encode(text), size - overlap, []
    for start in range(0, len(tokens), step):
        chunks.append(ENC.decode(tokens[start:start + size]))
        if start + size >= len(tokens):
            break
    return [c for c in chunks if c.strip()]


def chunk_id(blob_path: str, page: int, index: int) -> str:
    """Deterministic, so re-ingesting the same blob overwrites instead of duplicating."""
    return str(uuid.uuid5(NAMESPACE, f"{blob_path}#p{page}#c{index}"))


def _blob_filter(blob_path: str) -> models.Filter:
    return models.Filter(must=[models.FieldCondition(key="blob_path", match=models.MatchValue(value=blob_path))])


def ingested_blobs(collection: str) -> dict[str, str]:
    """{blob_path: etag} currently stored. shortcut: scrolls all points; fine for hundreds of chunks."""
    if not qdrant.collection_exists(collection):
        return {}
    found, offset = {}, None
    while True:
        points, offset = qdrant.scroll(collection, limit=256, offset=offset, with_payload=["blob_path", "etag"])
        for p in points:
            found[p.payload["blob_path"]] = p.payload["etag"]
        if offset is None:
            return found


def ensure_collection(collection: str, dim: int):
    if not qdrant.collection_exists(collection):
        qdrant.create_collection(collection, vectors_config=models.VectorParams(size=dim,
                                                                                distance=models.Distance.COSINE))
        qdrant.create_payload_index(collection, "blob_path", models.PayloadSchemaType.KEYWORD)
        log.info("created collection %s dim=%d", collection, dim)


def ingest(docs: list[dict], fetch, collection: str, size: int, overlap: int) -> dict:
    """docs: [{name, etag, last_modified}] from document-service; fetch(name) -> bytes."""
    existing = ingested_blobs(collection)
    report = {"collection": collection, "chunk_size": size, "chunk_overlap": overlap, "documents": [],
              "deleted": [], "embedding_tokens": 0}
    current = set()
    for d in docs:
        path = f"{config.CONTAINER}/{d['name']}"
        current.add(path)
        if existing.get(path) == d["etag"]:
            report["documents"].append({"name": d["name"], "status": "unchanged"})
            continue
        pages = extract_pages(d["name"], fetch(d["name"]))
        chunks = [(page, i, c) for page, text in pages for i, c in enumerate(chunk_text(text, size, overlap))]
        if not chunks:
            report["documents"].append({"name": d["name"], "status": "no_text"})
            continue
        vectors, tokens = embed([c for _, _, c in chunks])
        report["embedding_tokens"] += tokens
        ensure_collection(collection, len(vectors[0]))
        if path in existing:  # changed blob: drop old chunks first (page/chunk counts may differ)
            qdrant.delete(collection, points_selector=models.FilterSelector(filter=_blob_filter(path)))
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        points = [models.PointStruct(
            id=chunk_id(path, page, i), vector=v,
            payload={"document": d["name"], "blob_path": path, "page": page, "chunk_index": i,
                     "chunk_id": chunk_id(path, page, i), "text": text, "etag": d["etag"],
                     "upload_date": str(d.get("last_modified")), "ingested_at": now,
                     "chunk_size": size, "chunk_overlap": overlap})
            for (page, i, text), v in zip(chunks, vectors)]
        for i in range(0, len(points), 64):
            qdrant.upsert(collection, points=points[i:i + 64], wait=True)
        status = "updated" if path in existing else "added"
        log.info("ingested %s status=%s pages=%d chunks=%d embedding_tokens=%d", d["name"], status, len(pages),
                 len(points), tokens)
        report["documents"].append({"name": d["name"], "status": status, "pages": len(pages), "chunks": len(points)})
    for path in set(existing) - current:  # blob deleted from storage
        qdrant.delete(collection, points_selector=models.FilterSelector(filter=_blob_filter(path)))
        report["deleted"].append(path)
        log.info("removed chunks for deleted blob %s", path)
    report["collection_points"] = qdrant.count(collection).count if qdrant.collection_exists(collection) else 0
    return report


# ---------- query ----------
def retrieve(question: str, collection: str, top_k: int, threshold: float) -> tuple[list[dict], int]:
    vectors, tokens = embed([question])
    if not qdrant.collection_exists(collection):
        return [], tokens
    hits = qdrant.query_points(collection, query=vectors[0], limit=top_k, score_threshold=threshold,
                               with_payload=True).points
    log.info("retrieved %d chunk(s) top_k=%d threshold=%.2f scores=%s", len(hits), top_k, threshold,
             [round(h.score, 3) for h in hits])
    return [{**h.payload, "score": round(h.score, 4)} for h in hits], tokens


def build_messages(tpl: dict, question: str, chunks: list[dict]) -> list[dict]:
    context = "\n\n".join(f"[Source: {c['document']} | page {c['page']}]\n{c['text']}" for c in chunks) \
        or "(no context provided)"
    messages = [{"role": "system", "content": tpl["system"]}]
    for ex in tpl.get("few_shot", []):
        messages += [{"role": "user", "content": ex["user"]}, {"role": "assistant", "content": ex["assistant"]}]
    messages.append({"role": "user", "content": Template(tpl["user_template"]).safe_substitute(
        context=context, question=question)})
    return messages


class Source(BaseModel):
    document: str
    page: int


class RagAnswer(BaseModel):
    answer: str = Field(min_length=1)
    sources: list[Source]
    confidence: float = Field(ge=0, le=1)


def parse_answer(raw: str, chunks: list[dict]) -> tuple[RagAnswer | None, str]:
    """Validate model JSON and keep only sources that were actually retrieved. Returns (answer, problem)."""
    try:
        ans = RagAnswer.model_validate(json.loads(raw))
    except (json.JSONDecodeError, ValidationError, TypeError) as e:
        return None, f"invalid JSON: {str(e)[:200]}"
    retrieved = {(c["document"], c["page"]) for c in chunks}
    cited = [s for s in ans.sources if (s.document, s.page) in retrieved]
    dropped = len(ans.sources) - len(cited)
    ans.sources = list({(s.document, s.page): s for s in cited}.values())
    return ans, f"dropped {dropped} unretrieved source(s)" if dropped else ""

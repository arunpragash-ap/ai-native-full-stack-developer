"""Knowledge base: text extraction, chunking, embedding and org-scoped hybrid retrieval."""

import hashlib
import io
import re
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.ai.embeddings import embed_texts
from app.core import aws
from app.core.errors import Invalid
from app.models import KbChunk, KbDocument

MAX_BYTES = 5 * 1024 * 1024
CATEGORIES = {"policy", "faq", "product", "refund"}
CHUNK_WORDS = 350
OVERLAP_WORDS = 40


def extract_text(filename: str, data: bytes) -> str:
    name = filename.lower()
    if name.endswith(".pdf"):
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        return "\n\n".join((p.extract_text() or "") for p in reader.pages)
    if name.endswith((".txt", ".md", ".markdown")):
        return data.decode("utf-8", errors="replace")
    raise Invalid("Unsupported file type. Use .txt, .md or .pdf")


def chunk_text(body: str) -> list[tuple[str | None, str]]:
    """Split by markdown headings, then by word windows with overlap. Returns (heading, text) pairs."""
    sections: list[tuple[str | None, str]] = []
    heading, buf = None, []
    for line in body.splitlines():
        m = re.match(r"^\s*#{1,6}\s+(.*)", line)
        if m:
            if "".join(buf).strip():
                sections.append((heading, "\n".join(buf).strip()))
            heading, buf = m.group(1).strip(), []
        else:
            buf.append(line)
    if "".join(buf).strip():
        sections.append((heading, "\n".join(buf).strip()))

    chunks = []
    for head, sec in sections:
        words = sec.split()
        if len(words) <= CHUNK_WORDS:
            chunks.append((head, sec))
            continue
        start = 0
        while start < len(words):
            chunks.append((head, " ".join(words[start:start + CHUNK_WORDS])))
            start += CHUNK_WORDS - OVERLAP_WORDS
    return chunks


def ingest_document(db: Session, org_id: uuid.UUID, title: str, category: str, filename: str, data: bytes,
                    *, store_raw: bool = True) -> KbDocument:
    if category not in CATEGORIES:
        raise Invalid(f"category must be one of {sorted(CATEGORIES)}")
    if len(data) > MAX_BYTES:
        raise Invalid("File too large (max 5 MB)")
    body = extract_text(filename, data)
    if not body.strip():
        raise Invalid("No text could be extracted from the document")

    doc = KbDocument(org_id=org_id, title=title, category=category, status="processing",
                     content_hash=hashlib.sha256(data).hexdigest())
    db.add(doc)
    db.flush()
    if store_raw:
        doc.s3_key = aws.org_key(org_id, "kb", f"{doc.id}-{re.sub(r'[^A-Za-z0-9._-]', '_', filename)}")
        aws.put_object(doc.s3_key, data)

    pieces = chunk_text(body)
    vectors = embed_texts([f"{title}. {h or ''}. {t}" for h, t in pieces])
    for i, ((head, txt), vec) in enumerate(zip(pieces, vectors, strict=True)):
        db.add(KbChunk(org_id=org_id, document_id=doc.id, seq=i, heading=head, text=txt, embedding=vec))
    doc.status = "ready"
    db.flush()
    return doc


_SEARCH_SQL = text("""
WITH vec AS (
    SELECT c.id, 1 - (c.embedding <=> CAST(:qvec AS vector)) AS sim,
           row_number() OVER (ORDER BY c.embedding <=> CAST(:qvec AS vector)) AS rnk
    FROM kb_chunks c JOIN kb_documents d ON d.id = c.document_id
    WHERE c.org_id = :org_id AND d.org_id = :org_id AND d.status = 'ready'
    ORDER BY c.embedding <=> CAST(:qvec AS vector)
    LIMIT :pool
), fts AS (
    SELECT c.id, row_number() OVER (ORDER BY ts_rank(c.tsv, to_tsquery('english', :tsq)) DESC) AS rnk
    FROM kb_chunks c JOIN kb_documents d ON d.id = c.document_id
    WHERE c.org_id = :org_id AND d.org_id = :org_id AND d.status = 'ready'
      AND :tsq <> '' AND c.tsv @@ to_tsquery('english', :tsq)
    ORDER BY ts_rank(c.tsv, to_tsquery('english', :tsq)) DESC
    LIMIT :pool
), fused AS (
    SELECT id, sum(1.0 / (60 + rnk)) AS rrf FROM (
        SELECT id, rnk FROM vec UNION ALL SELECT id, rnk FROM fts
    ) u GROUP BY id
)
SELECT c.id AS chunk_id, c.document_id, d.title, c.heading, c.text, f.rrf,
       COALESCE(v.sim, 1 - (c.embedding <=> CAST(:qvec AS vector))) AS sim,
       (ft.id IS NOT NULL) AS fts_hit
FROM fused f
JOIN kb_chunks c ON c.id = f.id
JOIN kb_documents d ON d.id = c.document_id
LEFT JOIN vec v ON v.id = f.id
LEFT JOIN fts ft ON ft.id = f.id
WHERE c.org_id = :org_id
ORDER BY f.rrf DESC
LIMIT :k
""")


def _tsquery(query: str) -> str:
    words = [w for w in re.findall(r"[a-zA-Z]{3,}", query.lower())][:12]
    return " | ".join(dict.fromkeys(words))


def search(db: Session, org_id: uuid.UUID, query: str, k: int = 5) -> list[dict]:
    """Hybrid search (vector + full-text, Reciprocal Rank Fusion). Always filtered by org_id."""
    qvec = embed_texts([query])[0]
    rows = db.execute(_SEARCH_SQL, {"qvec": str(qvec), "org_id": org_id, "tsq": _tsquery(query),
                                    "pool": max(20, k * 4), "k": k}).mappings().all()
    return [{"chunk_id": str(r["chunk_id"]), "document_id": str(r["document_id"]), "title": r["title"],
             "heading": r["heading"], "text": r["text"], "score": round(float(r["sim"]), 4),
             "rrf": round(float(r["rrf"]), 5), "keyword_match": bool(r["fts_hit"])} for r in rows]

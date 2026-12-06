from fastapi import APIRouter, Depends, File, Form, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api import serializers as S
from app.core import aws
from app.core.db import get_db
from app.core.errors import NotFound
from app.core.tenancy import TenantContext, require
from app.models import KbChunk, KbDocument
from app.repos import get_owned, scoped
from app.services import knowledge

router = APIRouter(prefix="/api/kb", tags=["knowledge"])


@router.post("/documents", status_code=201)
def upload(file: UploadFile = File(...), title: str = Form(...), category: str = Form(...),
           ctx: TenantContext = Depends(require("kb:write")), db: Session = Depends(get_db)):
    doc = knowledge.ingest_document(db, ctx.org_id, title, category, file.filename or "doc.txt", file.file.read())
    db.commit()
    return S.kb_document(doc)


@router.get("/documents")
def list_documents(ctx: TenantContext = Depends(require("kb:read")), db: Session = Depends(get_db)):
    docs = db.execute(scoped(KbDocument, ctx).order_by(KbDocument.created_at.desc())).scalars().all()
    counts = dict(db.execute(select(KbChunk.document_id, func.count()).where(KbChunk.org_id == ctx.org_id)
                             .group_by(KbChunk.document_id)).all())
    return {"items": [S.kb_document(d, counts.get(d.id, 0)) for d in docs]}


@router.get("/documents/{doc_id}")
def get_document(doc_id: str, ctx: TenantContext = Depends(require("kb:read")), db: Session = Depends(get_db)):
    doc = get_owned(db, KbDocument, doc_id, ctx, what="Document")
    chunks = db.execute(select(KbChunk).where(KbChunk.document_id == doc.id, KbChunk.org_id == ctx.org_id)
                        .order_by(KbChunk.seq)).scalars().all()
    return {**S.kb_document(doc, len(chunks)),
            "chunks": [{"id": str(c.id), "seq": c.seq, "heading": c.heading, "text": c.text} for c in chunks]}


@router.get("/documents/{doc_id}/download")
def download(doc_id: str, ctx: TenantContext = Depends(require("kb:read")), db: Session = Depends(get_db)):
    doc = get_owned(db, KbDocument, doc_id, ctx, what="Document")  # ownership check before presigning
    if not doc.s3_key:
        raise NotFound("No stored file for this document")
    return {"url": aws.presigned_get(doc.s3_key), "expires_in": 300}


@router.delete("/documents/{doc_id}", status_code=204)
def delete(doc_id: str, ctx: TenantContext = Depends(require("kb:write")), db: Session = Depends(get_db)):
    doc = get_owned(db, KbDocument, doc_id, ctx, what="Document")
    doc.status = "deleted"  # soft delete keeps historical citations resolvable; retrieval ignores it
    db.commit()


@router.get("/search")
def search(q: str, k: int = 5, ctx: TenantContext = Depends(require("kb:read")), db: Session = Depends(get_db)):
    return {"items": knowledge.search(db, ctx.org_id, q, min(k, 20))}

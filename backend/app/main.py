import logging

from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.routers import auth, config, conversations, evaluations, knowledge, regression
from app.core.db import get_db
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging

configure_logging()
log = logging.getLogger("app")

app = FastAPI(title="AI Support QA Platform", version="0.1.0", docs_url="/api/docs", openapi_url="/api/openapi.json")
install_error_handlers(app)

for r in (auth, conversations, knowledge, config, evaluations, regression):
    app.include_router(r.router)


@app.on_event("startup")
def _maybe_start_worker():
    from app.core.config import get_settings
    if get_settings().worker_inprocess:
        from app.workers.main import Worker
        Worker(concurrency=2).start()
        log.info("in-process worker enabled")


@app.get("/api/health")
def health(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"status": "ok"}

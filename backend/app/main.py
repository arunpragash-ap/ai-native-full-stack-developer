import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.routers import analytics, auth, config, conversations, evaluations, knowledge, playground, regression
from app.core.config import get_settings
from app.core.db import get_db
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging

configure_logging()
log = logging.getLogger("app")

@asynccontextmanager
async def lifespan(_app: FastAPI):
    worker = None
    if get_settings().worker_inprocess:  # local convenience only; production runs a separate worker service
        from app.workers.main import Worker
        worker = Worker(concurrency=2)
        worker.start()
        log.info("in-process worker enabled")
    yield
    if worker:
        worker.stop.set()


app = FastAPI(title="AI Support QA Platform", version="0.1.0", docs_url="/api/docs", openapi_url="/api/openapi.json",
              lifespan=lifespan)
install_error_handlers(app)

for r in (auth, conversations, knowledge, config, evaluations, regression, playground, analytics):
    app.include_router(r.router)




@app.get("/api/health")
def health(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"status": "ok"}

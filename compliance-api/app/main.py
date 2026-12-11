"""compliance-api entry point: uvicorn app.main:app"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.auth import router as auth_router
from app.config import check_required_settings, get_settings
from app.documents import router as documents_router
from app.errors import register_error_handlers
from app.export import router as export_router
from app.findings import router as findings_router
from app.health import router as health_router
from app.internal import router as internal_router
from app.requirements import router as requirements_router
from app.retrieval import chunks, search, sections
from app.review import router as review_router
from app.runs import internal_router as runs_internal_router
from app.runs import router as runs_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Fail at startup, not at the first login: the deploy's health check then fails visibly
    check_required_settings(get_settings())
    yield


app = FastAPI(title="AeroProof compliance-api", lifespan=lifespan)
register_error_handlers(app)
app.include_router(health_router)
app.include_router(auth_router)
app.include_router(requirements_router)
app.include_router(documents_router)
app.include_router(runs_router)
app.include_router(review_router)
app.include_router(export_router)
app.include_router(sections.public_router)
app.include_router(internal_router)
app.include_router(runs_internal_router)
app.include_router(findings_router)
app.include_router(chunks.router)
app.include_router(search.router)
app.include_router(sections.router)

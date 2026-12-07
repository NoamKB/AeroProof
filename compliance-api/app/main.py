"""compliance-api entry point: uvicorn app.main:app"""

import logging

from fastapi import FastAPI

from app.health import router as health_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

app = FastAPI(title="AeroProof compliance-api")
app.include_router(health_router)

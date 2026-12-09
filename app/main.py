import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from . import config
from .database import Base, SessionLocal, engine
from .exceptions import DomainError
from .logging_config import setup_logging
from .routers import inventory, orders, products

setup_logging()
log = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if config.AUTO_CREATE_TABLES:
        Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title="E-commerce & Inventory Backend (MVP)",
    description="Product catalog, inventory reservation, idempotent orders and a simulated "
                "payment step. Single FastAPI service; see README for scope and limitations.",
    version="2.0.0",
    lifespan=lifespan,
)


@app.exception_handler(DomainError)
async def domain_error_handler(request: Request, exc: DomainError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.get("/health", tags=["ops"])
def health():
    """Liveness + database connectivity."""
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        return {"status": "healthy", "database": "up"}
    except Exception:
        log.exception("health_check_failed")
        return JSONResponse(status_code=503, content={"status": "unhealthy", "database": "down"})


app.include_router(products.router)
app.include_router(inventory.router)
app.include_router(orders.router)

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from api.routers.evaluations import router as evaluations_router
from api.routers.runs import reconcile_stale_runs, reset_reconciliation_state
from api.routers.runs import router as runs_router
from db.config import get_settings
from db.session import check_db_connection, dispose_engine

logger = logging.getLogger(__name__)


def create_app() -> FastAPI:
    settings = get_settings()
    logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        logger.info("AgentGuard API starting (ollama_model=%s)", settings.ollama_model)
        reset_reconciliation_state()
        try:
            recovered = await reconcile_stale_runs()
            if recovered:
                logger.warning("Reconciled %d abandoned running run(s) to error", recovered)
        except (SQLAlchemyError, OSError) as exc:
            logger.warning("Skipping stale run reconciliation on startup (will retry): %s", exc)
        yield
        await dispose_engine()
        logger.info("AgentGuard API stopped")

    app = FastAPI(title="AgentGuard API", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health")
    async def health() -> JSONResponse:
        try:
            await check_db_connection()
        except (SQLAlchemyError, OSError, ValueError) as exc:
            logger.warning("Health check database failure: %s", exc)
            return JSONResponse(
                status_code=503,
                content={
                    "status": "degraded",
                    "database": "disconnected",
                    "error": type(exc).__name__,
                },
            )

        return JSONResponse(
            status_code=200,
            content={
                "status": "ok",
                "database": "connected",
                "ollama_model": settings.ollama_model,
            },
        )

    app.include_router(runs_router, prefix="/runs", tags=["runs"])
    app.include_router(evaluations_router, prefix="/runs", tags=["evaluations"])

    return app

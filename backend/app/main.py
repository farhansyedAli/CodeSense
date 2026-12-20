from contextlib import asynccontextmanager
import logging
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import update

from app.config import settings
from app.database import engine, Base
from app.logging_config import configure_logging
from app.routers import health, repositories, langgraph_test
from app.models import Repository
from app.routers import health, repositories, query, file, langgraph_test

from app.routers import graph
from app.routers import security

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown events."""
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            # Indexing runs in a background task, so a restart in the middle of it
            # leaves the row stuck as pending/indexing. Mark those as failed so they
            # can be re-indexed or deleted from the UI.
            await conn.execute(
                update(Repository)
                .where(Repository.status.in_(("pending", "indexing")))
                .values(status="failed", stage="error",
                        error_message="Indexing was interrupted because the server restarted.")
            )
    except Exception:
        logger.exception("Application database startup failed")
        raise
    logger.info("Application database tables ready")
    yield
    await engine.dispose()
    logger.info("Application shutdown complete")


def create_app() -> FastAPI:
    log_path = configure_logging()
    logger.info(
        "Application startup configured",
        extra={"retrieval_mode": settings.retrieval_mode, "stage": "startup"},
    )
    logger.info("Persistent log file: %s", log_path)
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_methods=settings.allowed_methods,
        allow_headers=settings.allowed_headers,
    )

    # API routes
    app.include_router(health.router)
    app.include_router(repositories.router, prefix="/api")
    app.include_router(langgraph_test.router)
    app.include_router(health.router)
    app.include_router(repositories.router, prefix="/api")
    app.include_router(query.router, prefix="/api")
    app.include_router(langgraph_test.router)
    app.include_router(file.router, prefix="/api")
    app.include_router(graph.router, prefix="/api")
    app.include_router(security.router, prefix="/api")

    # Serve the React frontend.
    # Development: run `npm run dev` inside frontend/ and open http://localhost:5173
    # (Vite forwards /api calls to this server).
    # Single-server mode: run `npm run build` inside frontend/ once, then this
    # server also serves the built app at http://localhost:8000.
    dist_dir = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
    index_file = dist_dir / "index.html"

    if (dist_dir / "assets").exists():
        app.mount("/assets", StaticFiles(directory=str(dist_dir / "assets")), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def frontend(full_path: str):
        # unknown /api/... paths must stay JSON 404s, not the web page
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found")
        if not index_file.exists():
            return JSONResponse({
                "status": "ok",
                "message": "CodeSense API is running. The React frontend is not built yet: "
                           "run `npm run dev` in frontend/ and open http://localhost:5173, "
                           "or run `npm run build` in frontend/ to serve it from this port.",
            })
        requested = (dist_dir / full_path).resolve()
        if full_path and requested.is_file() and dist_dir.resolve() in requested.parents:
            return FileResponse(str(requested))   # favicon, images in public/
        return FileResponse(str(index_file))      # the React app

    return app


app = create_app()
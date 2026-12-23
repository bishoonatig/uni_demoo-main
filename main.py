from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from api.router import api_router
from core.database import apply_schema_migrations, connection_pool
from services.group_service import resync_all_term_groups


@asynccontextmanager
async def lifespan(_: FastAPI):
    if connection_pool is not None:
        connection_pool.open()
        try:
            with connection_pool.connection() as conn:
                apply_schema_migrations(conn)
                resync_all_term_groups(conn)
        except Exception:
            import logging
            logging.exception("Database initialization failed")
            raise
    try:
        yield
    finally:
        if connection_pool is not None:
            connection_pool.close()


def create_app() -> FastAPI:
    app = FastAPI(title="AAST Campus Timetable Generator", lifespan=lifespan)
    app.include_router(api_router)

    @app.middleware("http")
    async def revalidate_frontend_assets(request, call_next):
        response = await call_next(request)
        path = request.url.path
        if path == "/" or path.startswith("/static/"):
            # Always let the browser check for updated HTML, JS, and CSS.
            response.headers["Cache-Control"] = "no-cache, must-revalidate"
        return response

    static_dir = Path(__file__).resolve().parent / "static"
    if static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/")
    def home():
        return FileResponse("index.html")

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)

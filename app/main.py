"""The web server: API, live events and the built interface."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.api.accounts import router as accounts_router
from app.api.runs import router as runs_router
from app.config import PROJECT_ROOT, get_settings, problems, warnings
from app.harness.runner import manager
from app.utils.logger import logger

settings = get_settings()
UI = PROJECT_ROOT / "ui" / "dist"


@asynccontextmanager
async def lifespan(_: FastAPI):
    if found := problems():
        raise RuntimeError("; ".join(found))
    for text in warnings():
        logger.warning(text)
    manager.recover()
    yield
    await manager.shutdown()


app = FastAPI(
    title=settings.api_title, version=__version__, lifespan=lifespan,
    description="A coding agent that runs on your own model key. Sign up, save a key for any provider, then `POST /api/v1/runs`. "
                "Follow a task at `/runs/{id}/events` and inspect it at `/runs/{id}/trace`.")
app.add_middleware(
    CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip() and o.strip() != "*"],
    allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
app.include_router(accounts_router, prefix="/api/v1")
app.include_router(runs_router, prefix="/api/v1")


@app.get("/health")
@app.get("/api/v1/health", include_in_schema=False)
def health():
    return {"status": "healthy", "version": __version__}


if UI.is_dir():
    app.mount("/app", StaticFiles(directory=UI, html=True), name="ui")


@app.get("/", include_in_schema=False)
def home():
    if UI.is_dir():
        return RedirectResponse("/app/")
    return {"message": "The API is running. Build the interface with `npm run build` in ui/.", "docs": "/docs"}

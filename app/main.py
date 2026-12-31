"""FastAPI application: the API, plus the built web UI when it exists."""

import asyncio
import json
import mimetypes
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers

from app.accounts import Accounts
from app.api.account import router as account_router
from app.api.signin import router as signin_router
from app.api.agents import router as agents_router
from app.api.insights import router as insights_router
from app.api.lab import router as lab_router
from app.api.routes import router
from app.api.sessions import router as sessions_router
from app.coding.manager import SessionManager
from app.config import PROJECT_ROOT, get_settings
from app.errors import SDLCError
from app.insight.manager import InsightManager
from app.orchestration.runner import RunManager
from app.utils.logger import logger

UI_DIR = PROJECT_ROOT / "ui" / "dist"
mimetypes.add_type("application/wasm", ".wasm")  # slim containers have no list of types, and browsers insist on this one
mimetypes.add_type("text/javascript", ".js")


async def clean_up(app: FastAPI) -> None:
    """Free the disk space of old work while the server runs, which can be for months."""
    while True:
        await asyncio.sleep(6 * 3600)
        try:
            await asyncio.to_thread(app.state.sessions.clear_old)
            await asyncio.to_thread(app.state.insights.clear_old)
        except Exception:  # the next round may work, and the server must go on either way
            logger.exception("Could not clear old workspaces")


@asynccontextmanager
async def lifespan(app: FastAPI):
    current = get_settings()
    app.state.accounts = Accounts(current)
    app.state.runs = RunManager(current, app.state.accounts)
    app.state.sessions = SessionManager(current, app.state.accounts, app.state.runs.cache)
    app.state.sessions.recover()
    app.state.insights = InsightManager(current, app.state.accounts)
    app.state.insights.recover()
    if app.state.accounts.is_empty:
        logger.warning("There are no accounts yet. The first person to sign up becomes the owner of this server.")
    cleaning = asyncio.create_task(clean_up(app))
    yield
    cleaning.cancel()
    await app.state.insights.shutdown()
    await app.state.sessions.shutdown()
    await app.state.runs.shutdown()
    app.state.accounts.close()


settings = get_settings()
app = FastAPI(
    title=settings.api_title,
    version=settings.api_version,
    description="A coding agent on your own model key: interactive sessions, tickets to tested changes, and pull request reviews.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_methods=["*"],
    allow_headers=["*"],
)


_HERE = {"localhost", "127.0.0.1", "[::1]", "testserver"}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    # A page on the internet can point its own name at this computer. The name gives it away.
    if get_settings().local_token and re.sub(r":\d+$", "", request.headers.get("host", "")) not in _HERE:
        return JSONResponse({"detail": "This app answers on localhost only"}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    if not request.url.path.startswith(("/docs", "/redoc")):  # these load their scripts from a CDN
        response.headers["Content-Security-Policy"] = (
            # wasm-unsafe-eval: the physics engine of the robotics lab is WebAssembly. It does not allow eval of text.
            "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'"
        )
    return response


class Pages(StaticFiles):
    """The web UI. Without these headers browsers guess how long to keep the page, and show an old one after an update."""

    def file_response(self, full_path, stat_result, scope, status_code=200):
        packed = Path(f"{full_path}.gz")  # made by the build. The physics engine is 6 MB without
        accepts = "gzip" in Headers(scope=scope).get("accept-encoding", "")
        if accepts and packed.is_file():
            response = FileResponse(packed, status_code, media_type=mimetypes.guess_type(str(full_path))[0] or "application/octet-stream")
            response.headers["Content-Encoding"] = "gzip"
        else:
            response = super().file_response(full_path, stat_result, scope, status_code)
        if packed.is_file():
            response.headers["Vary"] = "Accept-Encoding"
        named_by_content = Path(full_path).parent.name == "assets"  # the build puts a hash in these names
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable" if named_by_content else "no-cache"
        return response


@app.exception_handler(SDLCError)
async def show_error(request: Request, exc: SDLCError):
    return JSONResponse({"detail": str(exc)}, status_code=exc.status_code)


app.include_router(account_router, prefix="/api/v1")
app.include_router(signin_router, prefix="/api/v1")
app.include_router(router, prefix="/api/v1")
app.include_router(sessions_router, prefix="/api/v1")
app.include_router(insights_router, prefix="/api/v1")
app.include_router(agents_router, prefix="/api/v1")
app.include_router(lab_router, prefix="/api/v1")


@app.get("/api/v1/scoreboard")
def scoreboard():
    """How good the checks are, measured by bench/run.py. Public: it holds nothing about anyone."""
    place = PROJECT_ROOT / "data" / "scoreboard.json"
    return JSONResponse(json.loads(place.read_text("utf-8"))) if place.is_file() else JSONResponse({"detail": "Not measured yet"}, status_code=404)


@app.get("/health")
@app.get("/api/v1/health")
async def health():
    return {"status": "healthy", "service": "AI SDLC Agent", "version": settings.api_version}


if UI_DIR.is_dir():
    app.mount("/", Pages(directory=UI_DIR, html=True), name="ui")
else:

    @app.get("/")
    async def root():
        return {"message": "AI SDLC Agent is running", "docs": "/docs", "ui": "Not built. Run `make build`."}

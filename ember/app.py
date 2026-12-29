"""Single-origin ASGI service. Only the panel static directory is served."""

import re
from contextlib import closing
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from . import core, data, identity, mcp, methods, reviews, web_csv, web_model

STATIC = Path(__file__).with_name("static")


def initialize(root: Path):
    if (root / ".backup").exists() or (root / ".incomplete").exists():
        raise ValueError("不能直接启动备份或未完成的还原目录")
    root.mkdir(exist_ok=True, parents=True, mode=0o700)
    for dirname in ("candidates", "datasets", "snapshots"):
        (root / dirname).mkdir(exist_ok=True, mode=0o700)
    with closing(core.connect(root)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        for module in (core, data, methods, reviews, mcp):
            db.executescript(module.SCHEMA)


def denied(request: Request, status: int):
    # Log route templates, never URLs, query text, request bodies or arbitrary path segments.
    route = getattr(request.scope.get("route"), "path", None) or "unmatched"
    if not request.url.path.startswith("/api/") and route == "unmatched":
        return
    params = request.path_params
    with closing(core.connect(request.app.state.root)) as db:
        project = db.execute("SELECT id FROM projects WHERE id=?", (params.get("project"),)).fetchone()
        # Only server-issued IDs. Never treat a hex-shaped piece of user input as safe log text.
        oid = version = None
        if project:
            for param, query in (
                (
                    "fid",
                    "SELECT f.id,o.version FROM files f JOIN objects o ON f.object_id=o.id WHERE o.project=:project AND f.id=:identifier",
                ),
                (
                    "evidence",
                    "SELECT id,version FROM objects WHERE project=:project AND evidence=:identifier",
                ),
                ("oid", "SELECT id,version FROM objects WHERE project=:project AND id=:identifier"),
                ("uid", "SELECT id,NULL FROM uploads WHERE project=:project AND id=:identifier"),
                ("key", "SELECT id,NULL FROM tasks WHERE project=:project AND id=:identifier"),
                (
                    "key",
                    "SELECT id,version FROM methods WHERE project=:project AND id=:identifier AND version=:version",
                ),
                (
                    "paper_id",
                    "SELECT p.id,r.round FROM papers p JOIN review_rounds r ON r.paper_id=p.id WHERE p.project=:project AND p.id=:identifier AND r.round=:number",
                ),
            ):
                if param not in params or (":version" in query and "version" not in params):
                    continue
                row = db.execute(query, {**params, "identifier": params[param]}).fetchone()
                if row:
                    oid, version = row
                    break
        core.audit(
            db,
            getattr(request.state, "actor", None),
            project[0] if project else None,
            f"{request.method} {route}",
            oid,
            version,
            result=str(status),
        )


def create_app(
    root: Path, *, frame_origin: str | None = None, web_model_config: web_model.Provider | None = None
):
    root = Path(root).resolve()
    initialize(root)
    app = FastAPI(title="EmberAgent", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.root = root
    app.state.web_model = web_model_config
    app.state.web_active = set()

    if frame_origin and not re.fullmatch(
        r"(?:http://127\.0\.0\.1:(?:\*|\d+)|https://[A-Za-z0-9.-]+(?::\d+)?)", frame_origin
    ):
        raise ValueError("无效的 DSH 面板来源")
    frame = frame_origin or "'none'"

    @app.middleware("http")
    async def headers(request, call_next):
        # Only the pre-reserved byte stream bypasses the JSON envelope limit.
        path = request.url.path
        raw = request.method == "PUT" and re.fullmatch(
            r"/api/projects/[^/]+/uploads/[0-9a-f]{32}/\d+/?", path
        )
        limit = 2 * 1024 * 1024 if path.endswith("/methods") else 128 * 1024
        response = None
        if not raw and request.method in ("POST", "PUT", "PATCH"):
            length = request.headers.get("content-length")
            if not length or not length.isascii() or not length.isdecimal():
                response = JSONResponse({"detail": "请提供请求长度"}, 411)
            elif len(length) > 10 or int(length) > limit:
                response = JSONResponse({"detail": "请求内容过大"}, 413)
        if response is None:
            response = await call_next(request)
        else:
            await run_in_threadpool(denied, request, response.status_code)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": (
                    f"default-src 'self'; frame-ancestors {frame}; base-uri 'none'; object-src 'none'; "
                    "form-action 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'"
                ),
            }
        )
        return response

    @app.exception_handler(RequestValidationError)
    def invalid(request, exc):
        denied(request, 422)
        return JSONResponse({"detail": "请检查必填项、格式与长度"}, 422)

    @app.exception_handler(HTTPException)
    def rejected(request, exc):
        denied(request, exc.status_code)
        return JSONResponse({"detail": exc.detail}, exc.status_code, headers=exc.headers)

    @app.get("/")
    @app.get("/index.html")
    @app.get("/web")
    @app.get("/web/")
    def panel():
        return FileResponse(STATIC / "index.html")

    @app.get("/health")
    def health():
        return {"ok": True}

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    for module in (identity, data, methods, reviews, web_model, web_csv):
        app.include_router(module.router, prefix="/api")
    app.include_router(mcp.router)
    return app

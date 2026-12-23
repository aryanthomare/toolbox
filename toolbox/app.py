import asyncio
import contextlib
import hashlib
import hmac
import os
from dataclasses import dataclass
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, ValidationError
from starlette.middleware.sessions import SessionMiddleware
from starlette.staticfiles import StaticFiles

from .backup import Backup
from .library import DamagedPart, Library, ModelChanged, PartNotFound
from .mcp_tools import build_mcp
from .models import CadDetails, Part, PartFields
from .onshape import NOT_CONFIGURED, Onshape, OnshapeError, upload_part

MB = 1024 * 1024
PHOTO_LIMIT = 20 * MB
STEP_LIMIT = 100 * MB
STATIC = Path(__file__).parent / "static"
CONTENT_POLICY = (
    "default-src 'self'; img-src 'self' blob: data:; connect-src 'self' blob:; "
    "script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; worker-src 'self' blob:; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
FORM_OVERHEAD = 2 * MB  # the other form fields sent with a file


@dataclass
class Settings:
    data: Path
    password: str
    token: str
    host: str = "127.0.0.1"
    port: int = 8765
    url: str = "http://127.0.0.1:8765"
    onshape: tuple[str, str, str, str] | None = None  # access key, secret key, document id, workspace id

    @classmethod
    def from_env(cls) -> "Settings":
        def required(name: str) -> str:
            return os.environ.get(name) or exit_with(f"Set {name} before starting Toolbox (see .env.example)")

        host = os.environ.get("TOOLBOX_HOST") or cls.host
        port = int(os.environ.get("TOOLBOX_PORT") or cls.port)
        names = ("ACCESS_KEY", "SECRET_KEY", "DOCUMENT_ID", "WORKSPACE_ID")
        onshape = tuple(os.environ.get(f"ONSHAPE_{name}", "") for name in names)
        return cls(
            data=Path(required("TOOLBOX_DATA")).expanduser(),
            password=required("TOOLBOX_PASSWORD"),
            token=required("TOOLBOX_TOKEN"),
            host=host,
            port=port,
            url=(os.environ.get("TOOLBOX_URL") or f"http://{host}:{port}").rstrip("/"),
            onshape=onshape if all(onshape) else None,
        )


def exit_with(message: str):
    raise SystemExit(message)


def same(given: str, expected: str) -> bool:
    return hmac.compare_digest(given.encode(), expected.encode())


def problem(status: int, message: str) -> JSONResponse:
    return JSONResponse({"detail": message}, status)


def readable(errors) -> str:
    return "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}".removeprefix(": ") for e in errors)


def body_limit(path: str) -> int:
    if path.endswith("/photos"):
        return PHOTO_LIMIT + FORM_OVERHEAD
    if path.endswith("/model"):
        return STEP_LIMIT + FORM_OVERHEAD
    return 4 * MB


def read_upload(file: UploadFile, limit: int) -> bytes:
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"The file is larger than {limit // MB} MB")
    return data


def web_only(request: Request) -> None:
    if request.state.who != "web":
        raise HTTPException(403, "Only the web page can do this")


class Login(BaseModel):
    password: str


class Change(BaseModel):
    delta: int


class Verified(BaseModel):
    verified: bool
    cad: CadDetails | None = None
    model_sha256: str | None = None


def create_app(settings: Settings) -> FastAPI:
    library = Library(settings.data, Backup(settings.data))
    onshape = Onshape(*settings.onshape, httpx.Client()) if settings.onshape else None
    mcp = build_mcp(library, settings.url, onshape)
    mcp_app = mcp.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        # Off because the guard below needs the agent token for every MCP request.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        async with mcp.session_manager.run():
            yield
        await asyncio.to_thread(library.backup.wait)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.library = library

    @app.middleware("http")
    async def guard(request: Request, call_next):
        """Everything needs a login unless it is listed here, and it is checked before the body is read."""
        path = request.url.path
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() == "bearer" and same(token, settings.token):
            request.state.who = "agent"
        elif path == "/mcp" or path.startswith("/mcp/"):
            return problem(401, "MCP needs the agent token")
        elif request.session.get("web"):
            request.state.who = "web"
        elif path not in ("/", "/api/login") and not path.startswith("/static/"):
            return problem(401, "Log in first")
        if request.method not in ("GET", "HEAD"):
            length = request.headers.get("content-length")
            if length is None and "transfer-encoding" in request.headers:
                return problem(411, "Send the file with a Content-Length")
            if int(length or 0) > body_limit(path):
                return problem(413, f"The upload is larger than {body_limit(path) // MB} MB")
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = CONTENT_POLICY
        response.headers.setdefault("Cache-Control", "no-cache")
        return response

    # Added last so it runs first and the guard can read the session.
    app.add_middleware(
        SessionMiddleware,
        secret_key=hashlib.sha256(f"{settings.password}\0{settings.token}".encode()).hexdigest(),
        session_cookie="toolbox",
        max_age=30 * 24 * 3600,
        same_site="lax",
        https_only=True,
    )

    app.add_exception_handler(PartNotFound, lambda request, error: problem(404, str(error)))
    for kind in (DamagedPart, ModelChanged):
        app.add_exception_handler(kind, lambda request, error: problem(409, str(error)))
    app.add_exception_handler(OnshapeError, lambda request, error: problem(502, str(error)))
    app.add_exception_handler(ValueError, lambda request, error: problem(422, str(error)))
    for kind in (ValidationError, RequestValidationError):
        app.add_exception_handler(kind, lambda request, error: problem(422, readable(error.errors())))

    @app.get("/")
    def page() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC))

    @app.post("/api/login", status_code=204)
    async def login(body: Login, request: Request) -> None:
        if not same(body.password, settings.password):
            await asyncio.sleep(1)
            raise HTTPException(401, "Wrong password")
        request.session["web"] = True

    @app.post("/api/logout", status_code=204)
    async def logout(request: Request) -> None:
        request.session.clear()

    @app.get("/api/status")
    def status() -> dict:
        return {
            "backup": library.backup.status(),
            "damaged": library.damaged(),
            "onshape": settings.onshape is not None,
        }

    @app.get("/api/parts")
    def search(
        text: str = "", category: str = "", location: str = "", in_stock: bool = False, unidentified: bool = False
    ) -> list[Part]:
        return library.search(text, category, location, in_stock, unidentified)

    @app.post("/api/parts", status_code=201)
    def add(fields: PartFields) -> Part:
        return library.add(fields)

    @app.get("/api/parts/{id}")
    def get(id: str) -> Part:
        return library.get(id)

    @app.patch("/api/parts/{id}")
    def update(id: str, changes: dict) -> Part:
        return library.update(id, changes)

    @app.delete("/api/parts/{id}", status_code=204, dependencies=[Depends(web_only)])
    def delete(id: str) -> None:
        library.delete(id)

    @app.post("/api/parts/{id}/quantity")
    def quantity(id: str, change: Change) -> Part:
        return library.adjust(id, change.delta)

    @app.post("/api/parts/{id}/photos")
    def add_photo(id: str, file: UploadFile) -> Part:
        return library.add_photo(id, read_upload(file, PHOTO_LIMIT))

    @app.get("/api/parts/{id}/photos/{name}")
    def photo(id: str, name: str) -> FileResponse:
        return FileResponse(
            library.photo(id, name),
            media_type="image/jpeg",
            headers={"Cache-Control": "private, max-age=31536000, immutable"},
        )

    @app.delete("/api/parts/{id}/photos/{name}")
    def delete_photo(id: str, name: str) -> Part:
        return library.delete_photo(id, name)

    @app.put("/api/parts/{id}/model")
    def set_model(id: str, step: UploadFile, details: str = Form(), script: str | None = Form(None)) -> Part:
        parsed = CadDetails.model_validate_json(details)
        return library.set_model(id, read_upload(step, STEP_LIMIT), parsed, script)

    @app.get("/api/parts/{id}/model.step")
    def step(id: str) -> FileResponse:
        return FileResponse(library.model_file(id, "step"), media_type="model/step", filename=f"{id}.step")

    @app.get("/api/parts/{id}/model.glb")
    def glb(id: str) -> FileResponse:
        path = library.model_file(id, "glb")
        return FileResponse(path, media_type="model/gltf-binary", headers={"Cache-Control": "no-cache"})

    @app.put("/api/parts/{id}/verified", dependencies=[Depends(web_only)])
    def verified(id: str, body: Verified) -> Part:
        return library.set_verified(id, body.verified, body.cad, body.model_sha256)

    @app.post("/api/parts/{id}/onshape")
    def upload(id: str) -> Part:
        if onshape is None:
            raise HTTPException(409, NOT_CONFIGURED)
        return upload_part(library, onshape, id)

    app.mount("/mcp", mcp_app)

    return app

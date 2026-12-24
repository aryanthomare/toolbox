import asyncio
import contextlib
import hmac
import ipaddress
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi import Path as PathParam
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from jwt import PyJWKClientConnectionError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, StringConstraints, ValidationError
from starlette.staticfiles import StaticFiles

from .access import CloudflareAccess
from .agent import Agent, AgentError, open_agent
from .backup import Backup
from .library import DamagedPart, Library, ModelChanged, PartNotFound
from .mcp_tools import build_mcp, local_address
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
    token: str
    host: str = "127.0.0.1"
    port: int = 8765
    url: str = "http://127.0.0.1:8765"
    wifi: bool = False  # lets devices on the same private network use the library without a login
    access_team: str = ""  # Cloudflare Access; without it only this computer can open the web page
    access_aud: str = ""
    onshape: tuple[str, str, str, str] | None = None  # access key, secret key, document id, workspace id
    agent_dir: Path | None = None  # the folder with OpenCode's settings; without it the web page has no agent

    @classmethod
    def from_env(cls) -> "Settings":
        def required(name: str) -> str:
            return os.environ.get(name) or exit_with(f"Set {name} before starting Toolbox (see .env.example)")

        wifi = os.environ.get("TOOLBOX_WIFI") == "1"
        host = os.environ.get("TOOLBOX_HOST") or ("0.0.0.0" if wifi else cls.host)
        port = int(os.environ.get("TOOLBOX_PORT") or cls.port)
        names = ("ACCESS_KEY", "SECRET_KEY", "DOCUMENT_ID", "WORKSPACE_ID")
        onshape = tuple(os.environ.get(f"ONSHAPE_{name}", "") for name in names)
        team = os.environ.get("TOOLBOX_ACCESS_TEAM", "").removeprefix("https://").rstrip("/")
        team = team.removesuffix(".cloudflareaccess.com")
        aud = os.environ.get("TOOLBOX_ACCESS_AUD", "")
        if bool(team) != bool(aud):
            exit_with("Set both TOOLBOX_ACCESS_TEAM and TOOLBOX_ACCESS_AUD, or neither (see .env.example)")
        agent_dir = os.environ.get("TOOLBOX_AGENT_DIR")
        return cls(
            data=Path(required("TOOLBOX_DATA")).expanduser(),
            token=required("TOOLBOX_TOKEN"),
            host=host,
            port=port,
            url=(os.environ.get("TOOLBOX_URL") or f"http://{cls.host if host == '0.0.0.0' else host}:{port}").rstrip("/"),
            wifi=wifi,
            access_team=team,
            access_aud=aud,
            onshape=onshape if all(onshape) else None,
            agent_dir=Path(agent_dir).expanduser() if agent_dir else None,
        )


def exit_with(message: str):
    raise SystemExit(message)


def same(given: str, expected: str) -> bool:
    return hmac.compare_digest(given.encode(), expected.encode())


def from_this_computer(request: Request) -> bool:
    """Checks the name too, so a tunnel or a website pointing its own name here is not treated as local."""
    return (
        request.client is not None
        and request.client.host in ("127.0.0.1", "::1")
        and request.url.hostname in ("localhost", "127.0.0.1", "::1")
        and "cf-connecting-ip" not in request.headers
    )


def from_private_network(request: Request) -> bool:
    """Only for an address made of numbers, so a website pointing its own name here gets nothing."""
    try:
        addresses = [ipaddress.ip_address(name or "") for name in (request.client and request.client.host, request.url.hostname)]
    except ValueError:
        return False
    return all(a.is_private and not a.is_loopback for a in addresses) and "cf-connecting-ip" not in request.headers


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
        raise HTTPException(403, "Do this on the computer that runs Toolbox, or after logging in with Google")


class Change(BaseModel):
    delta: int


class Message(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20_000)]


class Answer(BaseModel):
    allow: bool


class Verified(BaseModel):
    verified: bool
    cad: CadDetails | None = None
    model_sha256: str | None = None


def create_app(settings: Settings) -> FastAPI:
    library = Library(settings.data, Backup(settings.data))
    onshape = Onshape(*settings.onshape, httpx.Client()) if settings.onshape else None
    access = CloudflareAccess(settings.access_team, settings.access_aud) if settings.access_team else None
    agent = open_agent(settings.agent_dir, settings.token)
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
        if agent:
            await asyncio.to_thread(agent.close)
        await asyncio.to_thread(library.backup.wait)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.library = library
    app.state.agent = agent

    async def logged_in(request: Request) -> bool:
        token = request.headers.get("cf-access-jwt-assertion")
        return bool(access and token) and await asyncio.to_thread(access.is_person, token)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        """Every address needs the agent token or a person, and it is checked before the body is read."""
        path = request.url.path
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() == "bearer" and same(token, settings.token):
            request.state.who = "agent"
            at_home = from_this_computer(request) or from_private_network(request)
            local_address.set(str(request.base_url).rstrip("/") if at_home else "")
        elif path == "/mcp" or path.startswith("/mcp/"):
            return problem(401, "MCP needs the agent token")
        else:
            who = "web"
            try:
                person = from_this_computer(request) or await logged_in(request)
            except PyJWKClientConnectionError:
                return problem(503, "Can't reach Cloudflare to check your login. Try again soon")
            if not person and settings.wifi and from_private_network(request):
                person, who = True, "wifi"  # no login, so not the agent, which can run commands here
            if not person:
                return problem(401, "Log in through Cloudflare first, or open Toolbox at localhost on its own computer")
            # Browsers name the site a change comes from, so another website can't use this login.
            origin = request.headers.get("origin")
            if origin is not None and urlsplit(origin).netloc != request.headers.get("host"):
                return problem(403, "Another website tried to use Toolbox")
            request.state.who = who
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

    app.add_exception_handler(PartNotFound, lambda request, error: problem(404, str(error)))
    for kind in (DamagedPart, ModelChanged):
        app.add_exception_handler(kind, lambda request, error: problem(409, str(error)))
    app.add_exception_handler(OnshapeError, lambda request, error: problem(502, str(error)))
    app.add_exception_handler(AgentError, lambda request, error: problem(error.status, str(error)))
    app.add_exception_handler(ValueError, lambda request, error: problem(422, str(error)))
    for kind in (ValidationError, RequestValidationError):
        app.add_exception_handler(kind, lambda request, error: problem(422, readable(error.errors())))

    @app.get("/")
    def page() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC))

    @app.get("/api/status")
    def status(request: Request) -> dict:
        return {
            "backup": library.backup.status(),
            "damaged": library.damaged(),
            "onshape": settings.onshape is not None,
            "agent": agent is not None and request.state.who != "wifi",
            "agent_busy": agent is not None and agent.busy(),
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

    def need_agent() -> Agent:
        if agent is None:
            raise HTTPException(409, "The agent isn't set up. See TOOLBOX_AGENT_DIR in .env.example")
        return agent

    # Only a person can use these, so the agent can't approve its own requests with its token.
    chats = APIRouter(prefix="/api/agent/chats", dependencies=[Depends(web_only)])
    Running = Annotated[Agent, Depends(need_agent)]
    Id = Annotated[str, PathParam(pattern=r"^\w+$")]

    @chats.get("")
    def list_chats(agent: Running) -> dict:
        return agent.chats()

    @chats.post("", status_code=201)
    def create_chat(agent: Running, message: Message) -> dict:
        return {"id": agent.create(message.text)}

    @chats.get("/{id}")
    def read_chat(agent: Running, id: Id) -> dict:
        return agent.read(id)

    @chats.post("/{id}/messages", status_code=204)
    def send_message(agent: Running, id: Id, message: Message) -> None:
        agent.send(id, message.text)

    @chats.post("/{id}/approvals/{approval}", status_code=204)
    def answer_approval(agent: Running, id: Id, approval: Id, answer: Answer) -> None:
        agent.answer(id, approval, answer.allow)

    @chats.post("/{id}/stop", status_code=204)
    def stop_chat(agent: Running, id: Id) -> None:
        agent.stop(id)

    @chats.delete("/{id}", status_code=204)
    def delete_chat(agent: Running, id: Id) -> None:
        agent.delete(id)

    app.include_router(chats)
    app.mount("/mcp", mcp_app)

    return app

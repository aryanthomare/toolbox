import hashlib
import threading
import time

import httpx

from .library import Library
from .models import OnshapeLink, Part

SITE = "https://cad.onshape.com"
WAITS = (2, 4, 8, 15, 15, 15, 15, 15)  # seconds between checks; each check is an API call

NOT_CONFIGURED = (
    "Onshape isn't set up. Set ONSHAPE_ACCESS_KEY, ONSHAPE_SECRET_KEY, ONSHAPE_DOCUMENT_ID and ONSHAPE_WORKSPACE_ID"
)


class OnshapeError(Exception):
    """The message is safe to show."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


class Onshape:
    def __init__(self, access: str, secret: str, did: str, wid: str, client: httpx.Client):
        self.auth = (access, secret)
        self.did, self.wid = did, wid
        self.client = client
        self.lock = threading.Lock()  # one upload at a time, so a double click can't upload twice

    def _call(self, method: str, path: str, **options):
        try:
            reply = self.client.request(method, f"{SITE}/api/v6{path}", auth=self.auth, timeout=60, **options)
        except httpx.HTTPError as error:
            raise OnshapeError("Onshape didn't answer in time or can't be reached. Try again later") from error
        if reply.is_success:
            return reply.json()
        messages = {
            401: "Onshape refused the API key. Check it and its permissions",
            403: "Onshape refused the API key. Check it and its permissions",
            402: "The Onshape account's yearly API call limit has been reached",
            404: "Onshape can't find the document. Check the document and workspace ids",
            429: "Onshape's call limit has been reached. Try later; if it continues, the yearly limit is used up",
        }
        message = messages.get(reply.status_code, f"Onshape had a problem (error {reply.status_code})")
        raise OnshapeError(message, reply.status_code)

    def send(self, filename: str, step: bytes, element_id: str) -> tuple[str, str]:
        """Upload a new file, or replace the one in element_id. Returns the element and translation ids."""
        path = f"/blobelements/d/{self.did}/w/{self.wid}" + (f"/e/{element_id}" if element_id else "")
        files = {"file": (filename, step, "application/step")}
        # Without flattenAssemblies, the Part Studio drops every solid at the origin instead of in its place
        options = {"storeInDocument": "true", "flattenAssemblies": "true"}
        reply = self._call("POST", path, data=options, files=files)
        return reply.get("id") or element_id, reply.get("translationId") or ""

    def find(self, part_id: str) -> str:
        """The element an earlier upload made, or an empty string."""
        for element in self._call("GET", f"/documents/d/{self.did}/w/{self.wid}/elements"):
            if element.get("elementType") == "BLOB" and f"({part_id})" in element.get("name", ""):
                return element["id"]
        return ""

    def wait(self, translation_id: str) -> str:
        """Wait for the conversion. Returns the Part Studio's id, or an empty string if Onshape gave none."""
        for seconds in WAITS:
            time.sleep(seconds)
            reply = self._call("GET", f"/translations/{translation_id}")
            if reply.get("requestState") == "DONE":
                return next(iter(reply.get("resultElementIds") or []), "")
            if reply.get("requestState") == "FAILED":
                raise OnshapeError("Onshape could not convert the model", status=422)
        raise OnshapeError("Onshape is still converting the model. Try again in a few minutes")

    def url(self, element_id: str) -> str:
        return f"{SITE}/documents/{self.did}/w/{self.wid}/e/{element_id}" if element_id else ""


def upload_part(library: Library, onshape: Onshape, id: str) -> Part:
    def record(link: OnshapeLink) -> Part:
        """Save progress after each step, so a retry continues instead of uploading a second copy."""
        with library.lock:
            part = library.get(id)
            part.onshape = link
            if link.state == "done" and digest(library.model_file(id, "step").read_bytes()) != link.sha256:
                link.state = "outdated"
            library.save(part, f"Onshape upload of {id}: {link.state}")
            return part

    with onshape.lock:
        with library.lock:
            part = library.get(id)
            if part.cad is None:
                raise ValueError(f"Part {id!r} has no CAD model yet")
            step = library.model_file(id, "step").read_bytes()
        sha = digest(step)
        old = part.onshape
        same_model = old is not None and old.sha256 == sha
        if same_model and old.state == "done":
            return part

        if same_model and old.state == "pending" and old.translation_id:
            link = old
        else:
            element = old.element_id if old else ""
            link = OnshapeLink(element_id=element, url=old.url if old else "", sha256=sha, state="pending")
            record(link)
            if old and not element:
                element = onshape.find(id)
            filename = f"{part.name} ({id}).step".replace("/", "-").replace("\\", "-")
            try:
                sent = onshape.send(filename, step, element)
            except OnshapeError as error:
                if not (element and error.status == 404):
                    raise
                sent = onshape.send(filename, step, "")  # it was deleted in Onshape
            link.element_id, link.translation_id = sent
            link.url = link.url or onshape.url(link.element_id)
            record(link)

        try:
            studio = onshape.wait(link.translation_id) if link.translation_id else ""
        except OnshapeError as error:
            if error.status in (404, 422):
                link.state = "failed"
                record(link)
            raise
        link.url = onshape.url(studio) or link.url  # a replaced file updates its old tabs and returns none
        link.state = "done"
        return record(link)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

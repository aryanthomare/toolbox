import httpx
import pytest
from fastapi.testclient import TestClient

from toolbox import onshape as module
from toolbox.app import Settings, create_app
from toolbox.models import CadDetails, PartFields
from toolbox.onshape import Onshape, OnshapeError, upload_part


class FakeOnshape:
    """Stands in for cad.onshape.com, following its published schema."""

    def __init__(self):
        self.requests, self.elements, self.states, self.fail = [], [], [], {}

    def __call__(self, request):
        kind = (
            "poll" if "/translations/" in request.url.path
            else "list" if request.url.path.endswith("/elements")
            else "update" if "/e/" in request.url.path
            else "create"
        )  # fmt: skip
        self.requests.append((kind, request))
        failure = self.fail.pop(kind, None)
        if isinstance(failure, int):
            return httpx.Response(failure, json={"message": "no"})
        if kind == "list":
            return httpx.Response(200, json=self.elements)
        if kind == "poll":
            if isinstance(failure, Exception):
                raise failure
            state = self.states.pop(0) if self.states else "DONE"
            sent = [k for k, _ in self.requests if k in ("create", "update")]
            tabs = None if sent[-1:] == ["update"] else ["studio1"]  # replacing a file updates its tabs and lists none
            return httpx.Response(200, json={"requestState": state, "resultElementIds": tabs})
        if kind == "create":
            name = request.content.split(b'filename="')[1].split(b'"')[0].decode()
            self.elements.append({"id": f"blob{len(self.elements) + 1}", "name": name, "elementType": "BLOB"})
        if isinstance(failure, Exception):
            raise failure
        return httpx.Response(200, json={"id": self.elements[-1]["id"], "translationId": "t1"})

    @property
    def kinds(self):
        return [kind for kind, _ in self.requests]


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(module, "WAITS", (0, 0, 0))
    return FakeOnshape()


@pytest.fixture
def client(fake):
    return Onshape("access", "s3cret", "doc", "ws", httpx.Client(transport=httpx.MockTransport(fake)))


@pytest.fixture
def part(library, monkeypatch):
    # Reading STEP files is covered in test_cad.py.
    def inspect(step, glb):
        glb.write_bytes(b"glTF")
        return (51, 28, 1.6)

    monkeypatch.setattr("toolbox.library.inspect_step", inspect)
    part = library.add(PartFields(name="ESP32/v1", location="Secret drawer", description="Private note", quantity=7))
    return library.set_model(part.id, b"STEP one", details(), None)


def details():
    return CadDetails(accuracy="from_datasheet", overall=(51, 28, 1.6), overall_source="datasheet")


def test_upload_sends_only_name_and_step(library, client, fake, part):
    done = upload_part(library, client, part.id)
    assert fake.kinds == ["create", "poll"]
    request = fake.requests[0][1]
    assert request.url == "https://cad.onshape.com/api/v6/blobelements/d/doc/w/ws"
    assert request.headers["authorization"].startswith("Basic ")
    assert b"STEP one" in request.content
    assert b'name="flattenAssemblies"\r\n\r\ntrue' in request.content  # else every connector lands at the origin
    assert b'filename="ESP32-v1 (esp32-v1).step"' in request.content
    for private in (b"Secret", b"Private", b"quantity"):
        assert private not in request.content
    assert done.onshape.state == "done"
    assert done.onshape.url == "https://cad.onshape.com/documents/doc/w/ws/e/studio1"
    assert library.get(part.id) == done


def test_unchanged_model_makes_no_calls(library, client, fake, part):
    upload_part(library, client, part.id)
    fake.requests.clear()
    upload_part(library, client, part.id)
    assert fake.requests == []


def test_changed_model_updates_the_same_element(library, client, fake, part):
    upload_part(library, client, part.id)
    assert library.set_model(part.id, b"STEP two", details(), None).onshape.state == "outdated"
    fake.requests.clear()
    done = upload_part(library, client, part.id).onshape
    assert done.state == "done" and done.url.endswith("/e/studio1")  # still the model, not the raw file
    assert fake.kinds == ["update", "poll"]
    assert fake.requests[0][1].url.path.endswith("/e/blob1")
    assert b"STEP two" in fake.requests[0][1].content


def test_retry_after_timeout_does_not_duplicate(library, client, fake, part):
    fake.fail["poll"] = httpx.ReadTimeout("slow")
    with pytest.raises(OnshapeError, match="in time"):
        upload_part(library, client, part.id)
    assert library.get(part.id).onshape.state == "pending"
    assert upload_part(library, client, part.id).onshape.state == "done"
    assert fake.kinds == ["create", "poll", "poll"]


def test_lost_reply_to_the_upload_does_not_duplicate(library, client, fake, part):
    fake.fail["create"] = httpx.ReadTimeout("slow")
    with pytest.raises(OnshapeError):
        upload_part(library, client, part.id)
    assert upload_part(library, client, part.id).onshape.state == "done"
    assert fake.kinds == ["create", "list", "update", "poll"]


def test_never_reached_onshape_then_retry_creates(library, client, fake, part):
    fake.fail["create"] = 503
    with pytest.raises(OnshapeError):
        upload_part(library, client, part.id)
    assert upload_part(library, client, part.id).onshape.state == "done"
    assert fake.kinds == ["create", "list", "create", "poll"]


def test_element_deleted_in_onshape_is_created_again(library, client, fake, part):
    upload_part(library, client, part.id)
    library.set_model(part.id, b"STEP two", details(), None)
    fake.requests.clear()
    fake.fail["update"] = 404
    assert upload_part(library, client, part.id).onshape.element_id == "blob2"
    assert fake.kinds == ["update", "create", "poll"]


def test_failed_translation_can_be_retried(library, client, fake, part):
    fake.states = ["ACTIVE", "FAILED"]
    with pytest.raises(OnshapeError, match="could not convert"):
        upload_part(library, client, part.id)
    assert library.get(part.id).onshape.state == "failed"
    assert upload_part(library, client, part.id).onshape.state == "done"
    assert fake.kinds == ["create", "poll", "poll", "update", "poll"]


def test_still_converting_is_not_a_failure(library, client, fake, part):
    fake.states = ["ACTIVE"] * 3
    with pytest.raises(OnshapeError, match="still converting"):
        upload_part(library, client, part.id)
    assert library.get(part.id).onshape.state == "pending"


@pytest.mark.parametrize(
    "status, text", [(401, "key"), (403, "key"), (402, "call limit"), (429, "call limit"), (404, "document")]
)
def test_call_limit_message_and_others(library, client, fake, part, status, text):
    fake.fail["create"] = status
    with pytest.raises(OnshapeError, match=text) as error:
        upload_part(library, client, part.id)
    assert "s3cret" not in str(error.value)
    assert (library.folder(part.id) / "model.step").read_bytes() == b"STEP one"


def test_edit_during_upload_is_kept(library, client, fake, part, monkeypatch):
    wait = client.wait

    def edit_then_wait(translation_id):
        library.adjust(part.id, 1)
        return wait(translation_id)

    monkeypatch.setattr(client, "wait", edit_then_wait)
    assert upload_part(library, client, part.id).quantity == 8


def test_not_configured_and_no_model(library, client, tmp_path):
    plain = library.add(PartFields(name="LED"))
    with pytest.raises(ValueError, match="no CAD model"):
        upload_part(library, client, plain.id)
    app = create_app(Settings(data=tmp_path / "other", token="t"))
    with TestClient(app, base_url="https://testserver", headers={"Authorization": "Bearer t"}) as http:
        http.post("/api/parts", json={"name": "LED"})
        response = http.post("/api/parts/led/onshape")
        assert response.status_code == 409
        assert "ONSHAPE_ACCESS_KEY" in response.json()["detail"]

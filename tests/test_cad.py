import json

import pytest
from build123d import Box, Color, Cylinder, Pos, export_step
from fastapi.testclient import TestClient

from toolbox import library as module
from toolbox.app import Settings, create_app
from toolbox.library import ModelChanged
from toolbox.models import CadDetails, PartFields

AGENT = {"Authorization": "Bearer agent-token"}


def details(x=51.0, accuracy="from_datasheet", source="datasheet", **extra):
    return CadDetails(accuracy=accuracy, overall=(x, 28, 1.6), overall_source=source, **extra)


@pytest.fixture(scope="module")
def plate(tmp_path_factory):
    path = tmp_path_factory.mktemp("step") / "plate.step"
    export_step(Box(51, 28, 1.6), path)
    return path.read_bytes()


@pytest.fixture
def part(library):
    return library.add(PartFields(name="ESP32"))


def verify(library):
    seen = library.get("esp32")
    return library.set_verified("esp32", True, seen.cad, seen.model_sha256)


def files(library):
    return {p.name: p.read_bytes() for p in library.folder("esp32").iterdir() if p.is_file()}


def test_model_round_trip(library, part, plate):
    hole = {"name": "Hole 1", "kind": "mounting_hole", "position": (2.5, 2.5, 0), "size": (3,), "source": "datasheet"}
    saved = library.set_model("esp32", plate, details(dimensions=[hole]), "print('hi')")
    assert saved.cad.accuracy == "from_datasheet"
    assert library.get("esp32").cad.dimensions[0].size == (3,)
    assert saved.model_size == pytest.approx((51, 28, 1.6), abs=0.001)
    assert files(library)["model.step"] == plate
    assert files(library)["model.glb"].startswith(b"glTF")
    assert files(library)["model.py"] == b"print('hi')"


def preview_colors(glb):
    header = json.loads(glb[20 : 20 + int.from_bytes(glb[12:16], "little")])
    return [m["pbrMetallicRoughness"]["baseColorFactor"][:3] for m in header.get("materials", [])]


def test_preview_has_a_visible_color(library, part, plate, tmp_path):
    library.set_model("esp32", plate, details(), None)
    (grey,) = preview_colors(files(library)["model.glb"])
    assert max(grey) < 0.6  # white hides every feature of the part

    red = Box(51, 28, 1.6)
    red.color = Color(1, 0, 0)
    export_step(red, tmp_path / "red.step")
    library.set_model("esp32", (tmp_path / "red.step").read_bytes(), details(), None)
    assert preview_colors(files(library)["model.glb"])[0] == pytest.approx([1, 0, 0], abs=0.01)


def test_size_tolerance(library, part, plate):
    library.set_model("esp32", plate, details(51.05), None)
    with pytest.raises(ValueError, match=r"51\.2.*51\.0"):
        library.set_model("esp32", plate, details(51.2), None)


def test_failed_replacement_keeps_old_model(library, part, plate):
    library.set_model("esp32", plate, details(), "old script")
    verify(library)
    before = files(library)
    for garbage in (b"garbage", b"", plate[: len(plate) // 2]):
        with pytest.raises(ValueError, match="STEP"):
            library.set_model("esp32", garbage, details(), "new script")
    assert files(library) == before
    assert library.get("esp32").cad.accuracy == "verified"


def test_replacement_without_script_drops_the_old_script(library, part, plate):
    library.set_model("esp32", plate, details(), "old script")
    library.set_model("esp32", plate, details(), None)
    assert "model.py" not in files(library)


def test_estimated_cannot_be_from_datasheet(library, part, plate):
    guess = {"name": "USB", "kind": "connector", "position": (0, 14, 1.6), "size": (7, 9, 3), "source": "estimated"}
    for bad in (details(source="estimated"), details(dimensions=[guess])):
        with pytest.raises(ValueError, match="estimated"):
            library.set_model("esp32", plate, bad, None)
    ok = library.set_model("esp32", plate, details(accuracy="approximate", dimensions=[guess]), None)
    assert ok.cad.accuracy == "approximate"


def test_details_need_a_model_that_matches(library, part, plate):
    with pytest.raises(ValueError, match="no CAD model"):
        library.set_cad_details("esp32", details())
    with pytest.raises(ValueError, match="no CAD model"):
        library.set_verified("esp32", True)
    library.set_model("esp32", plate, details(), None)
    with pytest.raises(ValueError, match="60"):
        library.set_cad_details("esp32", details(60))
    with pytest.raises(ValueError, match="none"):
        library.set_cad_details("esp32", details(accuracy="none"))


def test_replacement_removes_verified(library, part, plate):
    library.set_model("esp32", plate, details(), None)
    assert verify(library).cad.accuracy == "verified"
    assert library.set_cad_details("esp32", details(origin_note="v2")).cad.accuracy == "from_datasheet"
    verify(library)
    assert library.set_model("esp32", plate, details(), None).cad.accuracy == "from_datasheet"


def test_verify_only_what_the_owner_saw(library, part, plate, tmp_path):
    seen = library.set_model("esp32", plate, details(), None)
    export_step(Box(51, 28, 1.6) - Pos(20, 10, 0) * Cylinder(1.5, 5), tmp_path / "other.step")
    library.set_model("esp32", (tmp_path / "other.step").read_bytes(), details(), None)
    with pytest.raises(ModelChanged):  # same details, different file
        library.set_verified("esp32", True, seen.cad, seen.model_sha256)

    seen = library.get("esp32")
    library.set_cad_details("esp32", details(origin_note="edited"))
    with pytest.raises(ModelChanged):  # same file, different details
        library.set_verified("esp32", True, seen.cad, seen.model_sha256)
    with pytest.raises(ModelChanged):
        library.set_verified("esp32", True)
    assert library.get("esp32").cad.accuracy == "from_datasheet"


def fail_on(monkeypatch, name, error):
    real = module.write_file

    def write(path, data):
        if path.name == name:
            monkeypatch.setattr(module, "write_file", real)
            raise error
        real(path, data)

    monkeypatch.setattr(module, "write_file", write)


def test_failed_write_puts_the_old_model_back(library, part, plate, monkeypatch):
    library.set_model("esp32", plate, details(), "old script")
    verify(library)
    before = files(library)
    fail_on(monkeypatch, "model.glb", PermissionError("in use"))
    with pytest.raises(PermissionError):
        library.set_model("esp32", plate + b"\n", details(), "new script")
    assert files(library) == before


def test_crash_while_replacing_never_leaves_verified(library, part, plate, monkeypatch):
    library.set_model("esp32", plate, details(), None)
    verify(library)
    fail_on(monkeypatch, "model.glb", SystemExit())
    with pytest.raises(SystemExit):
        library.set_model("esp32", plate + b"\n", details(), None)
    assert library.get("esp32").cad.accuracy == "approximate"


def test_unverify_returns_to_what_the_sources_allow(library, part, plate):
    library.set_model("esp32", plate, details(accuracy="approximate", source="estimated"), None)
    verify(library)
    assert library.set_verified("esp32", False).cad.accuracy == "approximate"


def test_script_never_runs(library, part, plate, tmp_path):
    marker = tmp_path / "marker"
    script = f"open({str(marker)!r}, 'w')"
    library.set_model("esp32", plate, details(), script)
    assert files(library)["model.py"].decode() == script
    assert not marker.exists()


def test_model_over_http(tmp_path, plate):
    app = create_app(Settings(data=tmp_path / "library", password="pw", token="agent-token"))
    with TestClient(app, base_url="https://testserver") as agent:
        agent.headers.update(AGENT)
        web = TestClient(app, base_url="https://testserver")
        web.post("/api/login", json={"password": "pw"})
        agent.post("/api/parts", json={"name": "ESP32"})
        url = "/api/parts/esp32/model"

        def put(d, step=plate):
            return agent.put(url, files={"step": step}, data={"details": json.dumps(d), "script": "x = 1"})

        good = details().model_dump()
        assert agent.get(url + ".glb").status_code == 404
        assert put({**good, "accuracy": "verified"}).status_code == 422
        assert put({**good, "overall": [1, 2]}).status_code == 422
        assert put(good, b"garbage").status_code == 422
        assert put(good).json()["cad"]["accuracy"] == "from_datasheet"
        assert agent.get(url + ".step").content == plate
        assert agent.get(url + ".glb").headers["content-type"] == "model/gltf-binary"

        verified = "/api/parts/esp32/verified"
        assert agent.put(verified, json={"verified": True}).status_code == 403
        assert web.put(verified, json={"verified": True}).status_code == 409
        seen = web.get("/api/parts/esp32").json()
        body = {"verified": True, "cad": seen["cad"], "model_sha256": seen["model_sha256"]}
        assert web.put(verified, json=body).json()["cad"]["accuracy"] == "verified"
        assert agent.patch("/api/parts/esp32", json={"cad": None}).status_code == 422

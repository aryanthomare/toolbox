import io
import threading

import pytest
from PIL import Image
from pydantic import ValidationError

from toolbox.library import DamagedPart, PartNotFound
from toolbox.models import PartFields


def image_bytes(fmt="PNG", size=(40, 20), **save):
    out = io.BytesIO()
    Image.new("RGB", size, "red").save(out, fmt, **save)
    return out.getvalue()


def test_add_get_round_trip(library):
    fields = PartFields(name="ESP32 DevKit V1", quantity=3, location="Drawer B2", specs={"Supply voltage": "3.3 V"})
    assert library.add(fields).id == "esp32-devkit-v1"
    part = library.get("esp32-devkit-v1")
    assert (part.name, part.quantity, part.location) == ("ESP32 DevKit V1", 3, "Drawer B2")
    assert part.specs == {"Supply voltage": "3.3 V"}
    assert library.add(fields).id == "esp32-devkit-v1-2"
    assert library.add(fields).id == "esp32-devkit-v1-3"


def test_emoji_name_gets_id(library):
    assert library.add(PartFields(name="🔋")).id == "part"
    assert library.get("part").name == "🔋"


def test_very_long_name_gets_usable_id(library):
    part = library.add(PartFields(name="x" * 200))
    assert len(part.id) <= 60
    assert library.get(part.id).name == "x" * 200


def test_rename_keeps_id(library):
    library.add(PartFields(name="Servo"))
    assert library.update("servo", {"name": "SG90 servo"}).id == "servo"
    assert library.get("servo").name == "SG90 servo"


def test_update_rejects_fields_that_are_not_editable(library):
    library.add(PartFields(name="Servo"))
    for change in ({"id": "other"}, {"photos": ["x.jpg"]}, {"quantity": -1}):
        with pytest.raises(ValueError):
            library.update("servo", change)
    assert library.get("servo").quantity == 1


@pytest.mark.parametrize("bad", ["../x", "..", "", "A", "a/b", "a\\b", "missing"])
def test_path_escape_rejected(library, bad):
    with pytest.raises(PartNotFound):
        library.get(bad)


def test_adjust_below_zero(library):
    library.add(PartFields(name="LED", quantity=2))
    with pytest.raises(ValueError, match="2"):
        library.adjust("led", -3)
    assert library.get("led").quantity == 2


def test_parallel_adjust(library):
    library.add(PartFields(name="LED", quantity=0))
    threads = [threading.Thread(target=library.adjust, args=("led", 1)) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert library.get("led").quantity == 20


def test_damaged_part(library):
    library.add(PartFields(name="Good"))
    library.add(PartFields(name="Bad"))
    path = library.root / "parts" / "bad" / "part.json"
    path.write_bytes(b'{"id": "bad", "na')
    assert library.damaged() == ["bad"]
    assert [p.id for p in library.search()] == ["good"]
    with pytest.raises(DamagedPart):
        library.update("bad", {"name": "Fixed"})
    assert path.read_bytes() == b'{"id": "bad", "na'


def test_search(library):
    library.add(PartFields(name="ESP32 DevKit", category="Microcontrollers", location="Drawer B2",
                           specs={"Radio": "Wi-Fi"}))
    library.add(PartFields(name="Nano", category="Microcontrollers", location="Shelf", quantity=0,
                           description="Small board"))
    library.add(PartFields())

    def ids(**kw):
        return [p.id for p in library.search(**kw)]

    assert ids(text="esp32") == ["esp32-devkit"]
    assert ids(text="SMALL") == ["nano"]
    assert ids(text="microcontrollers") == ["esp32-devkit", "nano"]
    assert ids(text="wi-fi") == ["esp32-devkit"]
    assert ids(text="devkit wi-fi") == ["esp32-devkit"]
    assert ids(text="devkit small") == []
    assert ids(category="microcontrollers") == ["esp32-devkit", "nano"]
    assert ids(location="drawer") == ["esp32-devkit"]
    assert ids(in_stock=True) == ["esp32-devkit", "unidentified"]
    assert ids(unidentified=True) == ["unidentified"]


@pytest.mark.parametrize("specs", [{"A0:GND": "0x48"}, {"a\nb": "1"}, {"Pinout": "1 VCC\n2 GND"}, {" ": "1"}])
def test_specs_fit_one_line_each(library, specs):
    with pytest.raises(ValidationError, match="spec"):
        PartFields(specs=specs)
    assert PartFields(specs={"Ratio": "1:48"}).specs == {"Ratio": "1:48"}


def test_unsafe_datasheet_url():
    with pytest.raises(ValidationError):
        PartFields(datasheet_url="javascript:alert(1)")
    assert PartFields(datasheet_url="").datasheet_url == ""
    assert PartFields(datasheet_url="https://example.com/a.pdf").datasheet_url == "https://example.com/a.pdf"


def test_photo(library):
    library.add(PartFields(name="Servo"))
    part = library.add_photo("servo", image_bytes("PNG"))
    saved = library.folder("servo") / "photos" / part.photos[0]
    with Image.open(saved) as img:
        assert (img.format, img.size) == ("JPEG", (40, 20))
    library.delete_photo("servo", part.photos[0])
    assert library.get("servo").photos == []
    assert not saved.exists()


def test_photo_is_turned_upright_shrunk_and_stripped(library):
    library.add(PartFields(name="Servo"))
    exif = Image.Exif()
    exif[0x0112] = 6  # stored sideways
    exif[0x010F] = "CameraMaker"
    part = library.add_photo("servo", image_bytes("JPEG", (3000, 1500), exif=exif))
    with Image.open(library.folder("servo") / "photos" / part.photos[0]) as img:
        assert img.size == (1000, 2000)
        assert not img.getexif()


def test_not_an_accepted_photo(library):
    library.add(PartFields(name="Servo"))
    for data in (b"hello", b"", image_bytes("GIF")):
        with pytest.raises(ValueError, match="JPEG, PNG or WebP"):
            library.add_photo("servo", data)
    assert library.get("servo").photos == []


def test_delete_photo_only_removes_listed_names(library):
    library.add(PartFields(name="Servo"))
    with pytest.raises(PartNotFound):
        library.delete_photo("servo", "../part.json")
    assert library.get("servo").name == "Servo"


def test_reading_while_writing(library):
    library.add(PartFields(name="LED", quantity=0))
    errors, stop = [], threading.Event()

    def read():
        while not stop.is_set():
            try:
                library.get("led")
            except Exception as error:
                errors.append(error)

    readers = [threading.Thread(target=read) for _ in range(4)]
    for t in readers:
        t.start()
    try:
        for _ in range(15):
            library.adjust("led", 1)
    finally:
        stop.set()
        for t in readers:
            t.join()
    assert errors == []
    assert library.get("led").quantity == 15

import hashlib
import io
import os
import re
import shutil
import tempfile
import threading
import unicodedata
import uuid
from pathlib import Path

from PIL import Image, ImageOps

from .backup import Backup
from .cad import check_details, has_estimates, inspect_step
from .models import UNIDENTIFIED, CadDetails, Part, PartFields

ID = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
WINDOWS_RESERVED = {"con", "prn", "aux", "nul", *(f"{d}{n}" for d in ("com", "lpt") for n in range(1, 10))}


class PartNotFound(Exception):
    pass


class DamagedPart(Exception):
    pass


class ModelChanged(Exception):
    pass


def make_id(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name)[:50].strip("-") or "part"
    return f"{slug}-part" if slug in WINDOWS_RESERVED else slug


def write_file(path: Path, data: bytes) -> None:
    """Replace a file whole, so a crash leaves either the old or the new one."""
    temp = path.with_name(f".{uuid.uuid4().hex}.tmp")
    try:
        temp.write_bytes(data)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def clean_photo(data: bytes) -> bytes:
    """Upright, at most 2000 px, on white, and without metadata such as GPS."""
    try:
        with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as original:
            image = ImageOps.exif_transpose(original)
            image.thumbnail((2000, 2000))
            image = image.convert("RGBA")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValueError("The photo must be a readable JPEG, PNG or WebP file") from error
    flat = Image.new("RGB", image.size, "white")
    flat.paste(image, mask=image.getchannel("A"))
    out = io.BytesIO()
    flat.save(out, "JPEG", quality=88)
    return out.getvalue()


class Library:
    """The only code that writes part folders."""

    def __init__(self, root: Path, backup: Backup):
        self.root = root
        self.backup = backup
        self.lock = threading.RLock()
        self.parts = root / "parts"
        self.parts.mkdir(parents=True, exist_ok=True)

    def folder(self, id: str) -> Path:
        path = self.parts / id
        if not ID.fullmatch(id) or not path.is_dir():
            raise PartNotFound(f"There is no part with the id {id!r}")
        return path

    def get(self, id: str) -> Part:
        path = self.folder(id) / "part.json"
        try:
            with self.lock:  # Windows can't replace a file that is being read
                data = path.read_bytes()
            part = Part.model_validate_json(data)
        except (OSError, ValueError) as error:
            raise DamagedPart(f"The details of part {id!r} can't be read: {path}") from error
        if part.id != id:
            raise DamagedPart(f"Part {id!r} contains the details of {part.id!r}: {path}")
        return part

    def save(self, part: Part, message: str) -> None:
        """Call while holding the lock."""
        write_file(self.parts / part.id / "part.json", part.model_dump_json(indent=2).encode())
        self.backup.commit(message)

    def add(self, fields: PartFields) -> Part:
        with self.lock:
            base = id = make_id(fields.name)
            number = 1
            while (self.parts / id).exists():
                number += 1
                id = f"{base}-{number}"
            part = Part(id=id, **fields.model_dump())
            (self.parts / id).mkdir()
            self.save(part, f"Add {id}")
            return part

    def update(self, id: str, changes: dict) -> Part:
        with self.lock:
            part = self.get(id)
            current = part.model_dump(include=set(PartFields.model_fields))
            fields = PartFields(**{**current, **changes})
            part = part.model_copy(update=fields.model_dump())
            self.save(part, f"Update {id}")
            return part

    def adjust(self, id: str, delta: int) -> Part:
        with self.lock:
            have = self.get(id).quantity
            if have + delta < 0:
                raise ValueError(f"Can't remove {-delta}: only {have} in stock")
            return self.update(id, {"quantity": have + delta})

    def _require_backup(self, id: str) -> None:
        if not self.backup.commit(f"Save {id} before deleting from it"):
            raise ValueError("Not deleted: the backup isn't working, so it could not be recovered")

    def delete(self, id: str) -> None:
        with self.lock:
            folder = self.folder(id)
            self._require_backup(id)
            shutil.rmtree(folder)
            self.backup.commit(f"Delete {id}")

    def _all(self) -> tuple[list[Part], list[str]]:
        parts, damaged = [], []
        for path in self.parts.iterdir():
            if path.is_dir():
                try:
                    parts.append(self.get(path.name))
                except DamagedPart, PartNotFound:
                    damaged.append(path.name)
        return sorted(parts, key=lambda p: (p.name.casefold(), p.id)), sorted(damaged)

    def damaged(self) -> list[str]:
        return self._all()[1]

    # shortcut: reads every part file per search, add an in-memory index if thousands of parts make it slow
    def search(self, text="", category="", location="", in_stock=False, unidentified=False) -> list[Part]:
        words = text.casefold().split()

        def matches(p: Part) -> bool:
            specs = " ".join(f"{k} {v}" for k, v in p.specs.items())
            haystack = f"{p.name} {p.description} {p.category} {specs}".casefold()
            return (
                all(word in haystack for word in words)
                and category.casefold() in ("", p.category.casefold())
                and location.casefold() in p.location.casefold()
                and (p.quantity > 0 or not in_stock)
                and (p.name == UNIDENTIFIED or not unidentified)
            )

        return [p for p in self._all()[0] if matches(p)]

    def add_photo(self, id: str, data: bytes) -> Part:
        photo = clean_photo(data)
        with self.lock:
            part = self.get(id)
            name = f"{uuid.uuid4().hex}.jpg"
            photos = self.folder(id) / "photos"
            photos.mkdir(exist_ok=True)
            write_file(photos / name, photo)
            part.photos.append(name)
            self.save(part, f"Add photo to {id}")
            return part

    def photo(self, id: str, name: str) -> Path:
        if name not in self.get(id).photos:
            raise PartNotFound(f"Part {id!r} has no photo {name!r}")
        return self.folder(id) / "photos" / name

    def delete_photo(self, id: str, name: str) -> Part:
        with self.lock:
            path = self.photo(id, name)
            self._require_backup(id)
            part = self.get(id)
            part.photos.remove(name)
            path.unlink(missing_ok=True)
            self.save(part, f"Delete photo from {id}")
            return part

    def model_file(self, id: str, kind: str) -> Path:
        path = self.folder(id) / f"model.{kind}"
        if not path.is_file():
            raise PartNotFound(f"Part {id!r} has no CAD model")
        return path

    def set_model(self, id: str, step: bytes, details: CadDetails, script: str | None) -> Part:
        self.get(id)
        # Everything is checked away from the part, so a bad file leaves the old model alone.
        with tempfile.TemporaryDirectory() as temp:
            new_step, new_glb = Path(temp) / "model.step", Path(temp) / "model.glb"
            new_step.write_bytes(step)
            size = inspect_step(new_step, new_glb)
            check_details(details, size)
            glb = new_glb.read_bytes()
        with self.lock:
            part = self.get(id)
            folder = self.folder(id)
            names = ("model.step", "model.glb", "model.py", "part.json")
            old = {folder / n: (folder / n).read_bytes() if (folder / n).exists() else None for n in names}
            try:
                if part.cad:
                    # If the server dies part way, the mix of old and new must not look trustworthy.
                    part.cad.accuracy = "approximate"
                    write_file(folder / "part.json", part.model_dump_json(indent=2).encode())
                write_file(folder / "model.step", step)
                write_file(folder / "model.glb", glb)
                if script:
                    write_file(folder / "model.py", script.encode())
                else:
                    (folder / "model.py").unlink(missing_ok=True)
                sha = hashlib.sha256(step).hexdigest()
                part = part.model_copy(update={"cad": details, "model_size": size, "model_sha256": sha})
                if part.onshape and part.onshape.state == "done" and part.onshape.sha256 != sha:
                    part.onshape.state = "outdated"
                self.save(part, f"Set CAD model of {id}")
            except OSError:
                for path, data in old.items():
                    if data is None:
                        path.unlink(missing_ok=True)
                    elif path.read_bytes() != data:
                        write_file(path, data)
                raise
            return part

    def _with_model(self, id: str) -> Part:
        part = self.get(id)
        if part.cad is None or part.model_size is None:
            raise ValueError(f"Part {id!r} has no CAD model yet")
        return part

    def set_cad_details(self, id: str, details: CadDetails) -> Part:
        with self.lock:
            part = self._with_model(id)
            check_details(details, part.model_size)
            part.cad = details
            self.save(part, f"Update CAD details of {id}")
            return part

    def set_verified(
        self, id: str, verified: bool, cad: CadDetails | None = None, model_sha256: str | None = None
    ) -> Part:
        """To verify, pass the details and model the owner was looking at: an agent may have changed them since."""
        with self.lock:
            part = self._with_model(id)
            if verified and (cad, model_sha256) != (part.cad, part.model_sha256):
                raise ModelChanged("The model has changed since you opened this page. Reload it and check again.")
            unverified = "approximate" if has_estimates(part.cad) else "from_datasheet"
            part.cad.accuracy = "verified" if verified else unverified
            self.save(part, f"{'Verify' if verified else 'Unverify'} CAD model of {id}")
            return part

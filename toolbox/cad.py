"""STEP checking and 3D previews. Run as a script, it reads one STEP file in its own process."""

import json
import subprocess
import sys
from pathlib import Path

from .models import CadDetails

TOLERANCE = 0.1  # mm
Size = tuple[float, float, float]


def inspect_step(step: Path, glb_out: Path) -> Size:
    """Return the model's size and write its preview. A separate process, so a bad file can't crash the server."""
    try:
        done = subprocess.run(
            [sys.executable, "-m", "toolbox.cad", str(step), str(glb_out)],
            cwd=Path(__file__).parent.parent,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=300,
        )
    except subprocess.TimeoutExpired as error:
        raise ValueError("The STEP file took more than 5 minutes to read") from error
    if done.returncode or not glb_out.is_file():
        raise ValueError("The STEP file can't be read or has no solid in it")
    return tuple(json.loads(done.stdout.splitlines()[-1]))


def check_details(details: CadDetails, model_size: Size) -> None:
    if details.accuracy == "verified":
        raise ValueError("Only the owner can mark a model verified, on the web page")
    if details.accuracy == "none":
        raise ValueError("Accuracy can't be 'none' when there is a model")
    if details.accuracy == "from_datasheet" and has_estimates(details):
        raise ValueError("Accuracy can't be 'from_datasheet' while a dimension is estimated; use 'approximate'")
    if any(abs(a - b) > TOLERANCE + 1e-6 for a, b in zip(details.overall, model_size)):
        raise ValueError(f"The recorded size {show(details.overall)} doesn't match the model's {show(model_size)}")


def has_estimates(details: CadDetails) -> bool:
    return "estimated" in (details.overall_source, *(d.source for d in details.dimensions))


def show(size: Size) -> str:
    return " x ".join(f"{n:.2f}" for n in size) + " mm"


def main(step: str, glb_out: str) -> None:
    from build123d import Color, export_gltf, import_step

    shape = import_step(step)
    if not shape.solids():
        sys.exit("no solid")
    size = shape.bounding_box().size
    if not any(node.color for node in (shape, *shape.descendants)):
        shape.color = Color(0.3, 0.36, 0.4)  # plain white hides every feature
    if not export_gltf(shape, glb_out, binary=True):
        sys.exit("no preview")
    print(json.dumps([size.X, size.Y, size.Z]))


if __name__ == "__main__":
    main(*sys.argv[1:])

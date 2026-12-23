"""The page edits specs as text, so check that reading them back can't change them."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

MODULE = (Path(__file__).parent.parent / "toolbox/static/specs.js").as_uri()


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_specs_survive_the_edit_form():
    script = f"""
    import {{ specsToText, readSpecs }} from {json.dumps(MODULE)};
    const odd = {{ "Address (A0:GND)": "0x48", Pinout: "1: VCC\\n2: GND" }};
    const plain = {{ Voltage: "3.3 V", Ratio: "1:48" }};
    const attempt = (f) => {{ try {{ return f(); }} catch (e) {{ return e.message; }} }};
    console.log(JSON.stringify([
      readSpecs(specsToText(odd), odd),
      readSpecs(specsToText(plain) + "\\nPins: 30\\n\\n", plain),
      attempt(() => readSpecs("no separator", plain)),
      attempt(() => readSpecs("Pins: 1\\nPins: 2", plain)),
    ]));"""
    done = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr
    untouched, edited, no_separator, repeated = json.loads(done.stdout)
    assert untouched == {"Address (A0:GND)": "0x48", "Pinout": "1: VCC\n2: GND"}
    assert edited == {"Voltage": "3.3 V", "Ratio": "1:48", "Pins": "30"}
    assert "no separator" in no_separator
    assert "Pins" in repeated

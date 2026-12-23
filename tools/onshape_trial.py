"""Throwaway trial: can a STEP file be uploaded to Onshape, then replaced in place?

uv run --env-file .env python tools/onshape_trial.py
uv run --env-file .env python tools/onshape_trial.py --replace <element id from the first run>
"""

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import httpx
from build123d import Box, Cylinder, Pos, export_step

API = "https://cad.onshape.com/api/v6"

parser = argparse.ArgumentParser()
parser.add_argument("--replace", metavar="ELEMENT_ID")
args = parser.parse_args()

names = ("ONSHAPE_ACCESS_KEY", "ONSHAPE_SECRET_KEY", "ONSHAPE_DOCUMENT_ID", "ONSHAPE_WORKSPACE_ID")
missing = [n for n in names if not os.environ.get(n)]
if missing:
    sys.exit("Set these in .env first: " + ", ".join(missing))
access, secret, did, wid = (os.environ[n] for n in names)

length = 60 if args.replace else 51
plate = Box(length, 28, 1.6) - Pos(20, 10, 0) * Cylinder(1.5, 5)
step = Path(tempfile.mkdtemp()) / "toolbox-trial-plate.step"
export_step(plate, step)

calls = 0
with httpx.Client(auth=(access, secret), timeout=60) as client:

    def call(method, path, **kwargs):
        global calls
        calls += 1
        response = client.request(method, API + path, **kwargs)
        print(f"\n{method} {path} -> {response.status_code}")
        try:
            body = response.json()
        except ValueError:
            sys.exit(response.text[:500])
        print(json.dumps(body, indent=2)[:3000])
        response.raise_for_status()
        return body

    path = f"/blobelements/d/{did}/w/{wid}" + (f"/e/{args.replace}" if args.replace else "")
    result = call(
        "POST",
        path,
        data={"storeInDocument": "true"},
        files={"file": (step.name, step.read_bytes(), "application/step")},
    )
    translation = result.get("translationId")
    for wait in (2, 4, 8, *[15] * 7):
        if not translation or result.get("requestState") in ("DONE", "FAILED"):
            break
        time.sleep(wait)
        result = call("GET", f"/translations/{translation}")

print(f"\nOnshape calls used: {calls}")

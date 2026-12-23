# Toolbox

Parts library: FastAPI web page and API, plus an MCP server, over plain files. See README.md and the design in docs/superpowers/specs/.

- Test: `uv run pytest -n 8`. Run: `uv run --env-file .env python -m toolbox`.
- Only `toolbox/library.py` writes library files. Every change goes through `Library.save`, which commits it.
- Every address needs a login unless `guard` in `toolbox/app.py` lists it.
- Units are mm. Origin is the lower-left footprint corner seen from above, Z = 0 at the underside.
- Agents can never mark a model verified or delete a part. Never run an uploaded CAD script on the server.
- Onshape gets only the part name and STEP file, and only when the owner asks. Uploads may be public and use a yearly call limit, so never call the real API in tests.
- Never commit secrets or library data here.
- Must run on Windows and macOS. Nothing here is Windows-only.

# Toolbox

Parts library: FastAPI web page and API, plus an MCP server, over plain files. See README.md and the design in docs/superpowers/specs/.

- Test: `uv run pytest -n 8`. Run: `uv run --env-file .env python -m toolbox`.
- Only `toolbox/library.py` writes library files. Every change goes through `Library.save`, which commits it.
- `guard` in `toolbox/app.py` protects every address: agents use the token, people come through Cloudflare Access or from localhost. With `TOOLBOX_WIFI=1`, devices on the private network get in as `wifi`, which `web_only` refuses.
- `toolbox/agent.py` runs OpenCode for the web page. Its routes are for people only, so the agent can't approve its own requests. Pass OpenCode only `TOOLBOX_TOKEN` and `LLM_API_KEY`, never the Onshape keys. Tests use `tests/fake_opencode.py`, never a real model.
- Units are mm. Origin is the lower-left footprint corner seen from above, Z = 0 at the underside.
- Agents can never mark a model verified or delete a part. Never run an uploaded CAD script on the server.
- Onshape gets only the part name and STEP file, and only when the owner asks. Uploads may be public and use a yearly call limit, so never call the real API in tests.
- A push to `main` is a release: GitHub tests it, builds the Docker image, and the server installs it within minutes. Changes to `deploy/server/compose.yaml` or `update.sh` must also be copied to the server by hand (see `deploy/SERVER.md`).
- `deploy/opencode.jsonc.example` is the live agent configuration on the server, not only an example.
- Never commit secrets or library data here.
- Must run on Windows, macOS and Linux. Nothing here is Windows-only.

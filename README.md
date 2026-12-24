# Toolbox

A private library of the electronics and hardware I own: what each part is, how many there are, where it is kept, and a CAD model accurate enough to design an enclosure around. People use the web page. Agents use the MCP server.

- Design: [docs/superpowers/specs/2026-12-22-toolbox-design.md](docs/superpowers/specs/2026-12-22-toolbox-design.md)
- The library itself lives in a separate folder with its own git repo, never in this one.

## Run it

Needs [uv](https://docs.astral.sh/uv/) and git.

```
uv sync
cp .env.example .env
uv run --env-file .env python -m toolbox
```

Fill in `.env` before the last step:

| Setting | Value |
|---|---|
| `TOOLBOX_DATA` | Folder for the library. Keep it outside this repo and outside OneDrive or iCloud |
| `TOOLBOX_TOKEN` | Token for agents. Make one with `python -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `TOOLBOX_URL` | The address agents use, such as `https://toolbox.example.com`. Leave blank to use it on this computer only |

Open http://localhost:8765. There is no login on the computer that runs Toolbox. Any other computer or phone needs the Cloudflare setup below, or the Wi-Fi setting.

To use a phone at home without Cloudflare, set `TOOLBOX_WIFI=1`, restart, and open `http://<this computer's Wi-Fi address>:8765`. Anyone on the network can then see, add and change parts, but not delete them or use the agent.

If this repo is inside OneDrive, set `UV_PROJECT_ENVIRONMENT` to a folder outside it, so OneDrive doesn't sync the installed packages.

## Host it on a server

[deploy/SERVER.md](deploy/SERVER.md) sets it up with Docker on a server with an Intel or AMD processor. After that, every push to `main` that passes the tests is installed there by itself.

## Host it on the Mac without Docker

1. Clone this repo, then follow "Run it" above.
2. Copy `deploy/com.toolbox.server.plist.example` to `~/Library/LaunchAgents/com.toolbox.server.plist` and replace the paths marked `CHANGE`.
3. Start it, now and at every login: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.toolbox.server.plist`. The Mac must log in by itself after a restart (System Settings > Users & Groups).
4. In Cloudflare One, add Google as a login method. Then create a self-hosted Access application for the whole address, such as `toolbox.example.com`, with a policy that allows **only your email address**. Do this before the next step, so the address is never open.
5. Create a Cloudflare tunnel, install `cloudflared` on the Mac with the command it shows, and point `toolbox.example.com` at `http://localhost:8765`.
6. Fill in `TOOLBOX_ACCESS_TEAM`, `TOOLBOX_ACCESS_AUD` and `TOOLBOX_URL`, then restart: `launchctl kickstart -k gui/$(id -u)/com.toolbox.server`

Toolbox checks Cloudflare's signature itself, so it refuses the address until step 6 is done. Cloudflare limits the size of an upload (100 MB on the Free plan).

## Back up the library

Every change is a commit in the library folder. To copy it elsewhere, create an empty **private** repo and run this in the library folder:

```
git remote add origin <address>
git push -u origin HEAD
```

The Mac must be able to push without typing a password. If a push fails, the web page says the backup is behind, and the next change tries again.

To restore a deleted part, find the commit that deleted it with `git log --oneline -- parts/<id>`, then:

```
git checkout <commit>~1 -- parts/<id>
```

It appears in Toolbox straight away. The next change commits it.

## Connect Claude Code

Agents can't log in with Google. In Cloudflare One, create a service token and add a second policy to the Access application with the action **Service Auth** that includes it.

On each computer, set `TOOLBOX_TOKEN`, `CF_ACCESS_CLIENT_ID` and `CF_ACCESS_CLIENT_SECRET` as environment variables, because the upload commands use them. Then:

```
claude mcp add --scope user --transport http toolbox https://toolbox.example.com/mcp/ --header "Authorization: Bearer <token>" --header "CF-Access-Client-Id: <id>" --header "CF-Access-Client-Secret: <secret>"
```

On the computer that runs Toolbox, use `http://localhost:8765/mcp/` with only the first header. On the same home network, use `http://<server address>:8765/mcp/` the same way. That link isn't encrypted.

Any other agent that supports MCP over HTTP can use the same address and headers. To research a part and save its model it also needs web access, a shell with `curl`, `uv` or Python, and `TOOLBOX_TOKEN` as an environment variable. Its instructions come from Toolbox: ask it to call `research_guide` first.

Keep the final slash. Connectors in the Claude apps can't send these headers, so use the web page on a phone.

Try: "Add this to Toolbox: three of these, drawer B2" with a photo, "Identify the unidentified parts in Toolbox", or "What could I build with what I have?"

## Research a part

Ask a connected agent "Research the Arduino Uno in Toolbox" or "Research everything without a CAD model". It identifies the part, finds the maker's drawings, builds a CAD model, and gives you a short list of sizes to check with calipers.

The instructions are in [.claude/skills/research-part/SKILL.md](.claude/skills/research-part/SKILL.md). Claude Code loads them as a skill in this repo, and any agent connected to Toolbox gets the same text from the `research_guide` tool. The agent needs web access and [uv](https://docs.astral.sh/uv/).

## Ask the agent from the web page

**Ask agent** on the library page and **Research** on a part's page use [OpenCode](https://opencode.ai) and a model you host. Without this setup the buttons are hidden.

1. Install OpenCode on the computer that runs Toolbox: `npm install -g @opencode/cli@2.6.7`. Other versions may not work with Toolbox.
2. Make a folder outside this repo. Copy `deploy/opencode.jsonc.example` into it as `opencode.jsonc` and `deploy/AGENTS.md.example` as `AGENTS.md`.
3. In `.env`, set `LLM_URL` and `LLM_MODEL` to the address and name of your model. If Toolbox doesn't use port 8765, change the `toolbox` address in `opencode.jsonc`.
4. Set `TOOLBOX_AGENT_DIR` to the folder and `LLM_API_KEY` to the model server's key, then restart. If the buttons don't appear, Toolbox's log says why. On the Mac, the plist's `PATH` must include the folder that holds `opencode`.

The agent shows you a card before it adds or changes a part, runs a command, or uploads to Onshape. Commands run with your own access to that computer, so read the command and script before you press **Allow**. It works on one chat at a time and can't see photos.

## Onshape

1. Create a document called "Toolbox Parts". Its address holds both ids: `/documents/<document id>/w/<workspace id>/`.
2. In Onshape, open My account > Developer > API keys and create a key that can read and write documents. The secret is shown only once.
3. Fill in the four `ONSHAPE_` settings and restart.

Models are uploaded only when you ask. Documents on a Free account are public. API calls have a [yearly limit](https://onshape-public.github.io/docs/auth/limits).

## Tests

```
uv run pytest -n 8
```

`toolbox/static/model-viewer.min.js` is [@google/model-viewer](https://github.com/google/model-viewer) 4.4.0, Apache License 2.0.

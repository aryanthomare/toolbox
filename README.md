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
| `TOOLBOX_PASSWORD` | Password for the web page |
| `TOOLBOX_TOKEN` | Token for agents. Make one with `python -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `TOOLBOX_URL` | The address agents use, such as `https://mac-name.tailnet-name.ts.net` |

Open http://localhost:8765 in Chrome or Firefox. Safari, and any other computer or phone, needs the `https://` address set up below, because the login is only kept over a secure connection. Changing the password or token logs everyone out.

If this repo is inside OneDrive, set `UV_PROJECT_ENVIRONMENT` to a folder outside it, so OneDrive doesn't sync the installed packages.

## Host it on the Mac

1. Clone this repo, then follow "Run it" above.
2. Copy `deploy/com.toolbox.server.plist.example` to `~/Library/LaunchAgents/com.toolbox.server.plist` and replace the paths marked `CHANGE`.
3. Start it, now and at every login: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.toolbox.server.plist`. The Mac must log in by itself after a restart (System Settings > Users & Groups).
4. Install Tailscale on the Mac, PC and phone, then run `tailscale serve --bg 8765` on the Mac. It prints the `https://` address. Don't use `tailscale funnel`, which opens it to the internet.
5. Put that address in `TOOLBOX_URL` and restart: `launchctl kickstart -k gui/$(id -u)/com.toolbox.server`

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

Set `TOOLBOX_TOKEN` as an environment variable on each computer, because the upload commands use it. Then:

```
claude mcp add --scope user --transport http toolbox https://<mac address>/mcp/ --header "Authorization: Bearer <token>"
```

Keep the final slash. Connectors in the Claude apps can't reach a private network, so use the web page on a phone.

Try: "Add this to Toolbox: three of these, drawer B2" with a photo, "Identify the unidentified parts in Toolbox", or "What could I build with what I have?"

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

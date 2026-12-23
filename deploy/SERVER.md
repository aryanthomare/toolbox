# Set up Toolbox on a server

For the agent on the server, the agent on the Mac, and the owner. Toolbox runs on the server in Docker. The model runs on the Mac. New versions install themselves.

## Rules for the agents

- Never print, paste or send a key: not in a chat, not to another agent, not in a commit. The owner puts keys into `.env` directly.
- The owner does every login and creates every token.
- Don't open ports on the router. Only Cloudflare reaches Toolbox from outside.
- Stop and ask the owner before changing anything else that runs on the server or the Mac.
- Use a test part for checks and tell the owner its id. Only the owner can delete it.

## What the owner provides

1. **A token to download new versions.** On GitHub: Settings > Developer settings > Personal access tokens > Tokens (classic), with only `read:packages`. When it expires, updates stop and the updater's log says so.
2. **The values for `.env`.** `TOOLBOX_TOKEN`, `LLM_API_KEY` and the four `ONSHAPE_` values are in the `.env` on the PC.
3. **`library.tar`**, made in step 3 below.

## 1. Mac: let the server reach the model

1. Start `llama-server` with `--host 0.0.0.0`, and keep its API key on.
2. If the macOS firewall is on, allow incoming connections for `llama-server`.
3. Ask the owner to reserve the Mac's address in the router, so it doesn't change.
4. Tell the server's agent the address and the model's name, never the key.

This link isn't encrypted. The owner accepted that for their own Wi-Fi.

## 2. Server: prepare

Needs an Intel or AMD processor and Docker with Compose. Check with `docker compose version` and `curl http://<Mac address>:8080/health`.

Log in with the owner's GitHub name and token (the owner types the token), then copy the setup files out of the image:

```
docker login ghcr.io
mkdir toolbox && cd toolbox
docker run --rm --entrypoint tar ghcr.io/aryanthomare/toolbox:latest -cf - -C /app/deploy/server . | tar -xf -
cp env.example .env && chmod 600 .env
```

The owner fills in `.env`. Leave the Cloudflare part empty for now. If a value contains `$`, put single quotes around it.

## 3. Move the library

Do this once, before Toolbox first starts on the server. On the PC, stop Toolbox and pack the library folder:

```
tar -cf library.tar -C <library folder> .
```

Copy `library.tar` to the server's `toolbox` folder, then:

```
docker compose run --rm -T --no-deps toolbox sh -c 'tar -xf - -C /data/library' < library.tar
```

From now on use only the server's copy. Changes made in the PC's copy won't reach it.

## 4. Start it

```
docker compose up -d updater
docker compose logs -f updater
```

The updater downloads Toolbox and starts it. Wait for "Toolbox is running", then open `http://<server address>:8765` from a phone or computer on the Wi-Fi (this needs `TOOLBOX_WIFI=1`). `localhost` is refused, because Docker hides which computer is asking.

After later changes to `.env` or `compose.yaml`, run `docker compose up -d`.

Check that the server can use the model. This should print `ok`:

```
docker compose exec toolbox sh -c 'curl -fsS -o /dev/null -H "Authorization: Bearer $LLM_API_KEY" "$LLM_URL/models" && echo ok'
```

## 5. Add the Google login

The agent, deleting parts and marking a model verified need this.

1. In Cloudflare One, add Google as a login method. Create a self-hosted Access application for the whole address, such as `toolbox.example.com`, with a policy that allows **only the owner's email address**. Do this before the next step.
2. Create a tunnel. Point `toolbox.example.com` at `http://toolbox:8765`. Copy its token.
3. In `.env`, fill in `COMPOSE_PROFILES=cloudflare`, `TUNNEL_TOKEN`, `TOOLBOX_URL`, `TOOLBOX_ACCESS_TEAM` and `TOOLBOX_ACCESS_AUD`, then run `docker compose up -d`.
4. Open the address in a private window. It must ask for a Google login. Then log in and send the agent a short question.

## Updates

Every push to `main` that passes the tests is installed within about 5 minutes. The updater waits for a running agent job, for up to 12 hours. If a new version doesn't start, it goes back to the last one that did.

| To | Run in the `toolbox` folder |
|---|---|
| See what the updater did | `docker compose logs updater` |
| Update now, even during a job | `docker compose exec updater sh /deploy/update.sh now` |
| Stay on one version | Set `TOOLBOX_IMAGE=ghcr.io/aryanthomare/toolbox:<commit>` in `.env`, then `docker compose up -d` |
| Get new setup files | Repeat the `docker run … tar` line from step 2, then `docker compose up -d --force-recreate updater`. `.env` is kept |

## Back up

The library is in Docker's `toolbox_data` volume. **`docker compose down -v` deletes it.** Save a copy with:

```
docker compose exec -T toolbox tar -cf - -C /data/library . > library-backup.tar
```

For a copy after every change, give the library its own private GitHub repo and a fine-grained token that can write only to that repo:

```
docker compose exec toolbox git -C /data/library remote add origin https://x-access-token:<token>@github.com/<name>/<library repo>.git
```

The next change sends everything. The web page says if the backup falls behind.

## What the agent can reach

Commands the owner allows run inside the container, without administrator rights. They can't see the server's other files. They can reach the library, the keys Toolbox itself uses, the internet and other devices on the network, so the owner should still read each card.

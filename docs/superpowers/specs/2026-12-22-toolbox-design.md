# Toolbox design

A private library of the electronics and hardware I own: what each part is, how many I have, where it is kept, and a CAD model accurate enough to design an enclosure around. People use it through a web page, agents through MCP.

Items marked **(call)** were chosen by Claude, not requested. Change any of them.

## Why

Start new projects from parts already in the drawers, without re-measuring them or re-buying things that were forgotten.

**It works if:** an agent asked "what could I build this with?" answers from real stock with real locations, and an enclosure designed around a part's model fits the first time.

**It fails if:** a guessed dimension looks as trustworthy as a measured one, the counts can't be trusted, or adding a part is tedious enough that it stops happening.

## Not included

Purchase tracking, low-stock alerts, multiple users, reserving parts for projects, access from the open internet, designing the enclosures themselves.

## Approaches considered

| | Trade-off | Decision |
|---|---|---|
| **A. STEP file made outside Onshape, then uploaded** | Exact geometry and reuses manufacturer models; no feature history in Onshape | **Picked.** These are reference parts, rarely edited |
| **B. Built natively in FeatureScript** | Dimensions editable in Onshape; more work and API calls per part | Rejected |

Storage: plain files were chosen over a database, so the library is readable, easy to back up and has a history in git.

## Hosting

- One Python process on the always-on Mac serves the web page, file API and MCP server at one address.
- Reachable at the owner's own domain through a Cloudflare tunnel, which also provides HTTPS. (Changed 2026-12-23; it was Tailscale.)
- Settings come from environment variables: data folder, agent token, Cloudflare Access team and AUD tag, Onshape keys. Secrets are never committed. The server refuses to start without the data folder and token.
- No Mac-only code, so it also runs on Windows for development and can move to another server.
- People log in with Google through Cloudflare Access, and the server checks Cloudflare's signature on every request. The computer running Toolbox needs no login at localhost. The file API and MCP use the agent token, plus a Cloudflare service token from other computers. (Changed 2026-12-23; it was a password.)
- Claude Code on the PC and Mac can connect. Connectors in the claude.ai apps cannot, because they can't send the Cloudflare service token. The phone uses the web page.

## Data

This repo holds code only. The library is a separate folder with its own private git repo **(call)**, so inventory never mixes with code.

```
parts/<id>/part.json    all details
          photos/       one or more pictures
          model.step    CAD file
          model.glb     3D preview, made by the server
          model.py      script that made the model, if there is one
```

`part.json` holds:

- `id` (permanent, made from the first name; a number is added if taken), `name`, `category`, `description`
- `quantity` (whole number, 0 or more), `location` (free text such as "Drawer B2")
- `specs` (name/value pairs, such as "Supply voltage": "3.3 V"), `datasheet_url`
- `cad`: accuracy, where the model came from, overall size, key features and Onshape link

Rules:

- Only a name or a photo is required. A photo-only part is saved as "Unidentified" for an agent to complete later.
- The server is the only writer. It handles one change at a time and replaces files whole, so a crash cannot leave a half-written part.
- Each change is committed to the library's git repo, then pushed. If a push fails, the change is kept, the page shows that backup is behind, and the next change retries.
- A damaged `part.json` is reported by name and does not stop the other parts loading.

## Adding a part

1. **With Claude Code:** give it a photo or name, plus quantity and location. It identifies the part, finds the datasheet, shows the entry, and saves after a yes.
2. **From the phone:** take a photo on the web page and type a location. Later, ask an agent to complete the unidentified parts.

The server itself does not call an AI model, so there is no extra API bill **(call)**.

## Web page

- **Library:** photo grid with search, plus category and location filters. Each card shows name, quantity, location and CAD accuracy.
- **Part:** photos, description, specs, datasheet link, rotatable 3D view, key dimensions with their sources, STEP download, Onshape link and upload button.
- **Edit:** every descriptive field, with quick +/- for quantity. Delete asks first and can be recovered from git.
- Works on a phone and with a keyboard. The 3D viewer is served locally, not from another site.

## CAD

Units are millimetres. The origin is the lower-left corner of the part's footprint seen from above, with Z = 0 at the underside of the board or body **(call)**.

Source order: manufacturer's model, then a build123d script written from datasheet dimensions, then measurements supplied by me. A photo alone never supplies a dimension.

Accuracy labels:

| Label | Meaning |
|---|---|
| None | No model |
| Approximate | At least one enclosure-critical dimension is estimated |
| From datasheet | Every enclosure-critical dimension comes from a manufacturer's drawing or model |
| Verified | I checked it against the real part. Only settable on the web page, never by an agent |

Enclosure-critical means overall size, mounting hole positions and diameters, connector positions and openings, and tallest components. Each is recorded with position, size and source. Clone boards often differ from the original drawing, so the part page suggests a caliper check until a model is verified.

Agents run the CAD script on their own machine and upload the results. The server stores scripts but never runs them, because running uploaded code would let any token holder control the Mac. The server opens each STEP file, rejects it if unreadable or if its overall size differs from the recorded size by more than 0.1 mm, and then makes the 3D preview. Replacing a model removes "Verified".

## Onshape

- Models go to one "Toolbox Parts" document through Onshape's API.
- Upload happens only on request, from the web page or an agent asked to do so. If the model has not changed since the last upload, no calls are made.
- Only the part name and geometry are sent, never photos, quantities or locations.
- The page warns that documents on a Free account are public. Manufacturer models may have terms against republishing, so the warning also covers those.
- Failures, including reaching the yearly call limit (reported as about 2,500 on Free and Standard), show a clear message and leave the local model untouched.

**Open risk:** uploading has not been tested, and a replaced model may not update enclosures that already reference it. The build starts with a small trial of upload and replacement. If references break, the page will warn before replacing.

## MCP tools

| Tool | Does |
|---|---|
| `search_parts` | Finds parts by text, category, location, in stock, or unidentified |
| `get_part` | Full details, including dimensions, accuracy and file links |
| `get_photo` | Returns the picture, so an agent can identify the part |
| `add_part`, `update_part` | Creates or edits descriptive fields |
| `adjust_quantity` | Adds or removes a count; refuses to go below zero |
| `set_cad_details` | Records dimensions, sources and accuracy, except "Verified" |
| `upload_to_onshape` | Sends the model, only when I ask |

Photos and CAD files go through the file API, because putting them in tool calls would be slow and costly. `get_part` tells the agent the address to use. Agents cannot delete parts **(call)**.

## Limits and errors

- Photos: JPEG, PNG or WebP up to 20 MB. STEP files up to 100 MB. Others are refused with the reason.
- File names from uploads are never used as paths.
- iPhone HEIC photos must arrive as JPEG, which phone browsers normally do on upload; this needs a check on the real phone.

## Technology

Python 3.14 managed by uv, FastAPI, the MCP Python SDK and build123d. Plain HTML, CSS and JavaScript with no build step. build123d STEP and GLB export was tested on Windows with Python 3.14; the Mac still needs checking.

## Testing

Automated tests cover storage, login and token checks, uploads, size checking, MCP tools, and Onshape calls against a stand-in. By hand: the Onshape trial, the web page on a phone, and one real part taken from photo to an Onshape model checked with calipers.

## Left to the builder

Visual styling, file layout in the code, category names, and the wording of messages.

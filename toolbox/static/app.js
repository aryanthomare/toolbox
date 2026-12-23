import { readSpecs, specsToText } from "/static/specs.js";

const view = document.querySelector("#view");
const toast = document.querySelector("#toast");
const PHOTO_TYPES = "image/jpeg,image/png,image/webp"; // iPhones convert HEIC to match this list
const ACCURACY = {
  none: "○ No CAD model",
  approximate: "◔ Approximate CAD",
  from_datasheet: "◑ CAD from datasheet",
  verified: "● Verified CAD",
};
const SOURCES = {
  manufacturer_model: "Manufacturer's model",
  datasheet: "Datasheet",
  measured: "Measured",
  estimated: "Estimated",
};
const KINDS = { mounting_hole: "Mounting hole", connector: "Connector", tall_component: "Tall component", other: "Other" };

let filters = { text: "", category: "", location: "", in_stock: false, unidentified: false };
let shown = -1;
let visit = 0; // goes up on every page change, so a slow reply can't draw over a newer page

/** Build an element. Text is always added as text, never as HTML. */
function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === false) continue;
    if (key in el && !key.includes("-") && key !== "list") el[key] = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  el.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}

async function api(method, path, body) {
  // The header makes Cloudflare answer 401 instead of redirecting when the login has expired.
  const options = { method, headers: { "X-Requested-With": "XMLHttpRequest" } };
  if (body instanceof FormData) options.body = body;
  else if (body !== undefined) {
    options.body = JSON.stringify(body);
    options.headers["Content-Type"] = "application/json";
  }
  let reply;
  try {
    reply = await fetch(`/api${path}`, options);
  } catch {
    throw new Error("Can't reach Toolbox. Check your connection, then reload the page.");
  }
  if (reply.status === 401) throw new Error("Your login has expired. Reload the page to log in again.");
  const data = reply.status === 204 ? null : await reply.json().catch(() => null);
  if (!reply.ok) throw new Error(data?.detail ?? `Something went wrong (error ${reply.status}).`);
  return data;
}

let toastTimer;
function say(message) {
  toast.textContent = message;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (toast.textContent = ""), 6000);
}

/** Run a button's action with the button turned off, and show any error. */
async function act(button, action) {
  button.disabled = true;
  try {
    await action();
  } catch (error) {
    say(error.message);
  } finally {
    button.disabled = false;
  }
}

function show(title, ...content) {
  document.title = title === "Toolbox" ? title : `${title} – Toolbox`;
  // Redrawing the same page after an action keeps the scroll position; a new page starts at the top.
  const top = shown === visit ? window.scrollY : 0;
  shown = visit;
  view.replaceChildren(...content.flat().filter(Boolean));
  view.querySelector("h1")?.focus({ preventScroll: true });
  window.scrollTo(0, top);
}

const heading = (text) => h("h1", { tabIndex: -1 }, text);
const tape = (location) => h("span", { className: location ? "tape" : "tape none" }, location || "No location yet");
const accuracyOf = (part) => part.cad?.accuracy ?? "none";
const accuracyBadge = (part) => h("span", { className: `accuracy ${accuracyOf(part)}` }, ACCURACY[accuracyOf(part)]);
const photoUrl = (part, name) => `/api/parts/${part.id}/photos/${name}`;
const mm = (numbers) => numbers.map((n) => Number(n.toFixed(2))).join(" × ") + " mm";

function photoForm(file) {
  const form = new FormData();
  form.append("file", file);
  return form;
}

/** A dialog that removes itself when closed. */
function openDialog(title, ...content) {
  const dialog = h("dialog", { "aria-label": title }, h("h2", {}, title), ...content);
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

function ask(title, action, danger, ...content) {
  return new Promise((resolve) => {
    let answer = false;
    const yes = h("button", { type: "button", className: danger ? "danger" : "main" }, action);
    const no = h("button", { type: "button" }, "Cancel");
    const dialog = openDialog(title, h("div", { className: "stack" }, ...content), h("div", { className: "row actions" }, no, yes));
    yes.onclick = () => { answer = true; dialog.close(); };
    no.onclick = () => dialog.close();
    dialog.addEventListener("close", () => resolve(answer));
  });
}

function card(part) {
  const picture = part.photos.length
    ? h("img", { className: "photo", src: photoUrl(part, part.photos[0]), alt: "", loading: "lazy" })
    : h("div", { className: "photo" }, "No photo");
  return h("li", {},
    h("a", { className: "drawer", href: `#/part/${part.id}` }, picture,
      h("div", { className: "text" },
        h("h2", {}, part.name, h("span", { className: `count ${part.quantity ? "" : "zero"}` }, `× ${part.quantity}`)),
        tape(part.location),
        accuracyBadge(part))));
}

function select(label, all, values, current, onchange) {
  const options = [h("option", { value: "" }, all), ...values.map((v) => h("option", { value: v }, v))];
  const el = h("select", {}, options);
  el.value = values.includes(current) ? current : "";
  el.onchange = () => onchange(el.value);
  return h("label", {}, label, el);
}

const distinct = (values) => [...new Set(values.filter(Boolean))].sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));

async function showLibrary() {
  const me = ++visit;
  const [everything, status] = await Promise.all([api("GET", "/parts"), api("GET", "/status")]);
  if (me !== visit) return;

  const grid = h("ul", { className: "grid" });
  const summary = h("p", { className: "quiet", role: "status" });
  let search = 0;
  const refresh = async () => {
    const mine = ++search;
    const { location, ...others } = filters;
    const query = new URLSearchParams(Object.entries(others).filter(([, value]) => value));
    try {
      const found = query.size ? await api("GET", `/parts?${query}`) : everything;
      // The server matches part of a location, so "Drawer 1" would also find "Drawer 10".
      const parts = found.filter((p) => !location || p.location === location);
      if (mine !== search || me !== visit) return;
      grid.replaceChildren(...parts.map(card));
      if (!everything.length) summary.textContent = "Your library is empty. Add your first part with a photo and a location.";
      else if (!parts.length) summary.textContent = "No parts match. Try fewer words or clear a filter.";
      else summary.textContent = `${parts.length} of ${everything.length} parts`;
    } catch (error) {
      say(error.message);
    }
  };
  const set = (key) => (value) => { filters[key] = value; refresh(); };
  const check = (label, key) => {
    const box = h("input", { type: "checkbox", checked: filters[key] });
    box.onchange = () => set(key)(box.checked);
    return h("label", { className: "check" }, box, label);
  };
  let typing;
  const text = h("input", { type: "search", value: filters.text, placeholder: "Name, category or spec" });
  text.oninput = () => { clearTimeout(typing); typing = setTimeout(() => set("text")(text.value), 200); };

  const categories = distinct(everything.map((p) => p.category));
  const locations = distinct(everything.map((p) => p.location));
  if (!categories.includes(filters.category)) filters.category = "";
  if (!locations.includes(filters.location)) filters.location = "";

  const add = h("button", { type: "button", className: "main" }, "Add part");
  add.onclick = () => addPart();

  show("Toolbox",
    h("header", { className: "bar" }, heading("Toolbox"),
      h("div", { className: "row" }, status.agent && h("a", { className: "button", href: "#/agent" }, "Ask agent"), add)),
    status.backup === "behind" && h("p", { className: "notice" }, "Backup is behind. Changes are saved here, and the next change will try the backup again."),
    status.damaged.length > 0 && h("p", { className: "notice" }, `Can't read the details of: ${status.damaged.join(", ")}. Restore them from the library's git history.`),
    h("div", { className: "filters", role: "search" },
      h("label", {}, "Search", text),
      select("Category", "All categories", categories, filters.category, set("category")),
      select("Location", "All locations", locations, filters.location, set("location")),
      check("In stock", "in_stock"),
      check("Unidentified", "unidentified")),
    summary, h("br"), grid,
    status.backup === "no_remote" && h("p", { className: "quiet" }, h("br"), "This library is only stored on this server. Add a git remote to back it up elsewhere."));
  await refresh();
}

function addPart() {
  const photo = h("input", { type: "file", accept: PHOTO_TYPES });
  const name = h("input", { autocomplete: "off", placeholder: "Leave empty to identify it later" });
  const quantity = h("input", { type: "number", min: 0, step: 1, value: 1, required: true });
  const location = h("input", { autocomplete: "off", placeholder: "Drawer B2" });
  const error = h("p", { className: "error", role: "alert" });
  const save = h("button", { className: "main" }, "Add part");
  const cancel = h("button", { type: "button" }, "Cancel");
  const form = h("form", {},
    h("label", {}, "Photo", photo), h("label", {}, "Name", name),
    h("label", {}, "Quantity", quantity), h("label", {}, "Location", location),
    error, h("div", { className: "row actions" }, cancel, save));
  const dialog = openDialog("Add part", form);
  let part;
  const finish = () => { dialog.close(); say("Part added"); openPart(part); };
  cancel.onclick = () => (part ? finish() : dialog.close());
  form.onsubmit = async (event) => {
    event.preventDefault();
    error.textContent = "";
    if (!part && !name.value.trim() && !photo.files.length) {
      error.textContent = "Add a photo or a name.";
      return;
    }
    save.disabled = true;
    try {
      part ??= await api("POST", "/parts", { name: name.value, quantity: Number(quantity.value), location: location.value });
      if (photo.files.length) await api("POST", `/parts/${part.id}/photos`, photoForm(photo.files[0]));
      finish();
    } catch (e) {
      error.textContent = part ? `The part was added, but its photo wasn't. ${e.message}` : e.message;
      if (part) {
        // Keep the part and let the photo be tried again.
        for (const field of [name, quantity, location]) field.disabled = true;
        save.textContent = "Try photo again";
        cancel.textContent = "Continue without photo";
      }
      save.disabled = false;
    }
  };
}

function openPart(part) {
  const target = `#/part/${part.id}`;
  if (window.location.hash === target) route();
  else window.location.hash = target;
}

function editPart(part) {
  const input = (key, props = {}) => h("input", { value: part[key], ...props });
  const name = input("name"), category = input("category"), location = input("location");
  const quantity = input("quantity", { type: "number", min: 0, step: 1, required: true });
  const datasheet = input("datasheet_url", { type: "url", placeholder: "https://" });
  const description = h("textarea", { rows: 4, value: part.description });
  const specs = h("textarea", { rows: 6, value: specsToText(part.specs) });
  const error = h("p", { className: "error", role: "alert" });
  const save = h("button", { className: "main" }, "Save changes");
  const cancel = h("button", { type: "button" }, "Cancel");
  const form = h("form", {},
    h("label", {}, "Name", name), h("label", {}, "Category", category), h("label", {}, "Location", location),
    h("label", {}, "Quantity", quantity), h("label", {}, "Description", description),
    h("label", {}, "Specs, one per line", specs, h("span", { className: "quiet" }, "Supply voltage: 3.3 V")),
    h("label", {}, "Datasheet link", datasheet), error, h("div", { className: "row actions" }, cancel, save));
  const dialog = openDialog("Edit part", form);
  cancel.onclick = () => dialog.close();
  form.onsubmit = async (event) => {
    event.preventDefault();
    save.disabled = true;
    try {
      const wanted = {
        name: name.value, category: category.value, location: location.value, quantity: Number(quantity.value),
        description: description.value, specs: readSpecs(specs.value, part.specs), datasheet_url: datasheet.value,
      };
      // Send only what changed here, so an agent's edit made meanwhile isn't undone.
      const changes = Object.fromEntries(Object.entries(wanted).filter(([k, v]) => JSON.stringify(v) !== JSON.stringify(part[k])));
      const updated = await api("PATCH", `/parts/${part.id}`, changes);
      dialog.close();
      drawPart(updated);
      say("Changes saved");
    } catch (e) {
      error.textContent = e.message;
      save.disabled = false;
    }
  };
}

function photosPanel(part, name) {
  const add = h("input", { type: "file", accept: PHOTO_TYPES, "aria-label": "Add a photo" });
  add.onchange = () => act(add, async () => {
    if (!add.files.length) return;
    say("Uploading photo…");
    const updated = await api("POST", `/parts/${part.id}/photos`, photoForm(add.files[0]));
    drawPart(updated);
    say("Photo added");
  });
  const addLabel = h("label", {}, part.photos.length ? "Add another photo" : "Add a photo", add);
  if (!part.photos.length) return h("section", { className: "panel" }, h("div", { className: "photo" }, "No photo"), addLabel);

  let current = 0;
  const main = h("img", { className: "photo", alt: `Photo of ${name}`, src: photoUrl(part, part.photos[0]) });
  const thumbs = part.photos.map((photo, i) => {
    const button = h("button", { type: "button", "aria-label": `Show photo ${i + 1}`, "aria-pressed": String(i === 0) },
      h("img", { src: photoUrl(part, photo), alt: "" }));
    button.onclick = () => {
      current = i;
      main.src = photoUrl(part, photo);
      thumbs.forEach((t, n) => t.setAttribute("aria-pressed", String(n === i)));
    };
    return button;
  });
  const remove = h("button", { type: "button", className: "danger" }, "Remove photo");
  remove.onclick = () => act(remove, async () => {
    if (!(await ask("Remove this photo?", "Remove photo", true, h("p", {}, "You can recover it from the library's git history.")))) return;
    drawPart(await api("DELETE", `/parts/${part.id}/photos/${part.photos[current]}`));
    say("Photo removed");
  });
  return h("section", { className: "panel" }, main, thumbs.length > 1 && h("div", { className: "row thumbs" }, thumbs), addLabel, h("div", {}, remove));
}

function stockPanel(part) {
  const count = h("span", { className: `count ${part.quantity ? "" : "zero"}`, role: "status" }, String(part.quantity));
  const step = (delta, label, text) => {
    const button = h("button", { type: "button", "aria-label": label }, text);
    button.onclick = () => act(button, async () => {
      const updated = await api("POST", `/parts/${part.id}/quantity`, { delta });
      part.quantity = updated.quantity;
      count.textContent = updated.quantity;
      count.classList.toggle("zero", !updated.quantity);
    });
    return button;
  };
  return h("div", { className: "row stock" }, step(-1, "Remove one", "−"), count, step(1, "Add one", "+"), h("span", { className: "quiet" }, "in stock"));
}

function table(head, rows) {
  return h("div", { className: "scroll" }, h("table", {},
    head && h("thead", {}, h("tr", {}, head.map((t) => h("th", { scope: "col" }, t)))),
    h("tbody", {}, rows.map(([first, ...rest]) => h("tr", {}, h("th", { scope: "row" }, first), rest.map((t) => h("td", {}, t)))))));
}

const onshapeWarning = () => [
  h("p", {}, "On a Free Onshape account, anyone can see the model and its name."),
  h("p", {}, "If the model came from a manufacturer, check that its terms allow sharing it."),
];

const source = (kind, note) => SOURCES[kind] + (note ? ` (${note})` : "");

function cadPanel(part, status) {
  const cad = part.cad;
  if (!cad) {
    return h("section", { className: "panel" }, h("h2", {}, "CAD model"),
      status.agent
        ? h("p", {}, "No model yet. Press Research to have the agent find the part's sizes and make one.")
        : h("p", {}, "No model yet. Ask Claude to make one from the datasheet, for example: ",
        h("em", {}, `"Make a CAD model for ${part.id} in Toolbox."`)));
  }
  import("/static/model-viewer.min.js").catch(() => say("The 3D view couldn't be loaded. You can still download the STEP file."));
  const viewer = h("model-viewer", {
    src: `/api/parts/${part.id}/model.glb`, alt: `3D model of ${part.name}`,
    "camera-controls": true, "touch-action": "pan-y", "shadow-intensity": "1",
    "camera-orbit": "30deg 50deg auto", exposure: "1.1",
  });
  const verified = cad.accuracy === "verified";
  const rows = [
    ["Overall size", mm(cad.overall), "", source(cad.overall_source)],
    ...cad.dimensions.map((d) => [
      `${d.name} (${KINDS[d.kind].toLowerCase()})`,
      (d.kind === "mounting_hole" && d.size.length === 1 ? "⌀ " : "") + mm(d.size),
      d.position.map((n) => Number(n.toFixed(2))).join(", "),
      source(d.source, d.source_note),
    ]),
  ];
  const dimensions = () => table(["Feature", "Size", "Position (x, y, z)", "Source"], rows);

  const verify = h("button", { type: "button", className: verified ? "" : "main" }, verified ? "Remove verified" : "Mark verified");
  verify.onclick = () => act(verify, async () => {
    if (!verified && !(await ask("Do these match the real part?", "Mark verified", false,
      h("p", {}, "Check each size with calipers."), dimensions()))) return;
    drawPart(await api("PUT", `/parts/${part.id}/verified`, 
      verified ? { verified: false } : { verified: true, cad, model_sha256: part.model_sha256 }));
    say(verified ? "Verified removed" : "Marked verified");
  });

  const link = part.onshape;
  const current = link?.state === "done";
  const send = h("button", { type: "button" }, link?.state === "outdated" ? "Update in Onshape" : "Upload to Onshape");
  send.onclick = () => act(send, async () => {
    const yes = await ask("Upload this model to Onshape?", send.textContent, false,
      ...onshapeWarning(),
      link?.element_id && h("p", {}, "This replaces the earlier upload. Enclosures that use it may need their references checked."));
    if (!yes) return;
    say("Uploading to Onshape. This can take a minute…");
    drawPart(await api("POST", `/parts/${part.id}/onshape`));
    say("Uploaded to Onshape");
  });

  return h("section", { className: "panel" },
    h("h2", {}, "CAD model"), accuracyBadge(part), viewer,
    !verified && h("p", { className: "notice" }, "Check the dimensions with calipers before you print an enclosure. Copies of a board often differ from the original drawing."),
    cad.origin_note && h("p", {}, cad.origin_note),
    dimensions(),
    h("p", { className: "quiet" }, "Positions are in mm from the lower-left corner seen from above. z = 0 is the underside."),
    h("div", { className: "row" },
      verify,
      h("a", { className: "button", href: `/api/parts/${part.id}/model.step`, download: "" }, "Download STEP"),
      link?.url && h("a", { className: "button", href: link.url, target: "_blank", rel: "noopener noreferrer" }, "Open in Onshape"),
      status.onshape && !current && send),
    link?.state === "outdated" && h("p", { className: "quiet" }, "The model has changed since it was uploaded to Onshape."),
    ["pending", "failed"].includes(link?.state) && h("p", { className: "quiet" }, "The last Onshape upload didn't finish. Upload again to continue it."));
}

let lastStatus = { onshape: false, agent: false };

function drawPart(part) {
  if (window.location.hash !== `#/part/${part.id}`) return; // the user has moved on
  const edit = h("button", { type: "button" }, "Edit");
  edit.onclick = () => editPart(part);
  const research = h("button", { type: "button" }, "Research");
  research.onclick = () => act(research, () => startChat(`Research ${part.name} (${part.id}) in Toolbox`));
  const remove = h("button", { type: "button", className: "danger" }, "Delete part");
  remove.onclick = () => act(remove, async () => {
    if (!(await ask(`Delete ${part.name}?`, "Delete part", true,
      h("p", {}, "This removes its details, photos and CAD model. You can recover them from the library's git history.")))) return;
    await api("DELETE", `/parts/${part.id}`);
    window.location.hash = "#/";
    say("Part deleted");
  });
  const specs = Object.entries(part.specs);
  show(part.name,
    h("nav", { className: "bar" }, h("a", { href: "#/" }, "← All parts")),
    h("header", { className: "bar" }, h("div", { className: "stack" }, heading(part.name), h("div", {}, tape(part.location))),
      h("div", { className: "row" }, lastStatus.agent && research, edit)),
    h("div", { className: "part" },
      h("div", { className: "stack" }, photosPanel(part, part.name),
        h("section", { className: "panel" }, h("h2", {}, "Details"), stockPanel(part),
          part.category && h("p", { className: "quiet" }, part.category),
          part.description && h("p", { className: "description" }, part.description),
          specs.length > 0 && table(null, specs),
          part.datasheet_url && h("p", {}, h("a", { href: part.datasheet_url, target: "_blank", rel: "noopener noreferrer" }, "Open datasheet")),
          h("p", { className: "quiet" }, `Id: ${part.id}`),
          h("div", {}, remove))),
      cadPanel(part, lastStatus)));
}

async function showPart(id) {
  const me = ++visit;
  const [part, status] = await Promise.all([api("GET", `/parts/${encodeURIComponent(id)}`), api("GET", "/status")]);
  if (me !== visit) return;
  lastStatus = status;
  drawPart(part);
}

const CHAT_STATES = {
  waiting: "Waiting for another job to finish",
  working: "Working…",
  asking: "Waiting for your answer",
  stopped: "Stopped",
  failed: "Failed",
  done: "",
};

async function startChat(text) {
  const { id } = await api("POST", "/agent/chats", { text });
  window.location.hash = `#/agent/${id}`;
}

/** A message box that keeps its text if sending fails. */
function messageForm(label, placeholder, send) {
  const box = h("textarea", { rows: 3, placeholder, maxLength: 20000 });
  const button = h("button", { className: "main" }, "Send");
  const form = h("form", { className: "message" }, h("label", {}, label, box), h("div", { className: "row actions" }, button));
  form.onsubmit = (event) => {
    event.preventDefault();
    if (box.value.trim()) act(button, async () => { await send(box.value); box.value = ""; });
  };
  box.onkeydown = (event) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) form.requestSubmit();
  };
  return form;
}

async function showAgent() {
  const me = ++visit;
  const { chats, warning } = await api("GET", "/agent/chats");
  if (me !== visit) return;
  show("Ask agent",
    h("nav", { className: "bar" }, h("a", { href: "#/" }, "← All parts")),
    h("header", { className: "bar" }, heading("Ask agent")),
    warning && h("p", { className: "notice" }, warning),
    h("div", { className: "stack" },
      h("section", { className: "panel" },
        messageForm("New chat", "Which 3.3 V sensors do I have?", startChat),
        h("p", { className: "quiet" }, "The agent uses the model on your Mac. It asks you before it adds or changes a part or runs a command. Start a new chat for each part.")),
      h("section", { className: "panel" }, h("h2", {}, "Chats"),
        chats.length
          ? h("ul", { className: "chats" }, chats.map((c) => h("li", {},
            h("a", { href: `#/agent/${c.id}` }, c.title), c.state && h("span", { className: "quiet" }, CHAT_STATES[c.state]))))
          : h("p", { className: "quiet" }, "No chats yet."))));
}

function approvalCard(chat, approval, refresh) {
  const answer = (allow) => async (event) => {
    await act(event.currentTarget, () => api("POST", `/agent/chats/${chat.id}/approvals/${approval.id}`, { allow }));
    await refresh();
  };
  const value = (v) => (typeof v !== "object" ? String(v)
    : Array.isArray(v) ? JSON.stringify(v) : h("div", {}, Object.entries(v).map(([k, x]) => h("div", {}, `${k}: ${typeof x === "object" ? JSON.stringify(x) : x}`))));
  const fields = Object.entries(approval.fields);
  return h("section", { className: "panel approval", "aria-label": approval.title },
    h("h2", {}, approval.title),
    approval.command && h("pre", {}, approval.command),
    fields.length > 0 && table(null, fields.map(([k, v]) => [k.replaceAll("_", " "), value(v)])),
    approval.action === "shell" && h("p", {}, "It runs with your own access to the computer that hosts Toolbox."),
    approval.action === "toolbox_upload_to_onshape" && onshapeWarning(),
    approval.scripts.map((s) => h("details", { open: true }, h("summary", {}, s.name), h("pre", {}, s.text))),
    h("div", { className: "row" },
      h("button", { type: "button", className: "main", onclick: answer(true) }, "Allow"),
      h("button", { type: "button", onclick: answer(false) }, "Refuse")),
    h("p", { className: "quiet" }, "Refusing stops the job. You can then say what to change."));
}

async function showChat(id) {
  const me = ++visit;
  const path = `/agent/chats/${encodeURIComponent(id)}`;
  const log = h("div", { className: "chat", role: "log" });
  const approvals = h("div", { className: "stack" });
  const status = h("p", { className: "quiet", role: "status" });
  const problem = h("p", { className: "notice", hidden: true });
  const stop = h("button", { type: "button" }, "Stop");
  const remove = h("button", { type: "button", className: "danger" }, "Delete chat");
  const form = messageForm("Message", "", async (text) => {
    await api("POST", `${path}/messages`, { text });
    await refresh();
  });
  let drawn = "", timer, request = 0;

  const draw = (chat) => {
    const running = ["waiting", "working", "asking"].includes(chat.state);
    clearTimeout(timer);
    if (running) timer = setTimeout(() => refresh().catch(retry), 1500);
    // Redraw only what changed, so reading a card or typing isn't interrupted.
    if (JSON.stringify(chat) === drawn) return;
    drawn = JSON.stringify(chat);
    const atEnd = window.innerHeight + window.scrollY > document.body.scrollHeight - 80;
    log.replaceChildren(...chat.items.map((i) => h("p", { className: i.kind }, i.kind === "you" && h("span", { className: "quiet" }, "You"), i.text)));
    approvals.replaceChildren(...chat.approvals.map((a) => approvalCard(chat, a, refresh)));
    const started = chat.items.at(-1)?.kind !== "you";
    status.textContent = chat.state === "working" && !started
      ? "Waiting for the model. The first reply can take a few minutes." : CHAT_STATES[chat.state];
    problem.textContent = chat.error;
    problem.hidden = !chat.error;
    stop.hidden = !running;
    form.hidden = running;
    if (atEnd) window.scrollTo(0, document.body.scrollHeight);
  };
  const refresh = async () => {
    const mine = ++request;
    const chat = await api("GET", path);
    if (me === visit && mine === request) draw(chat);
    return chat;
  };
  const retry = (error) => {
    if (me !== visit) return;
    say(error.message);
    timer = setTimeout(() => refresh().catch(retry), 5000);
  };
  stop.onclick = () => act(stop, async () => { await api("POST", `${path}/stop`); await refresh(); });
  remove.onclick = () => act(remove, async () => {
    if (!(await ask("Delete this chat?", "Delete chat", true, h("p", {}, "This also stops its job. Parts it added stay in your library. You can't undo this.")))) return;
    await api("DELETE", path);
    window.location.hash = "#/agent";
    say("Chat deleted");
  });

  const chat = await api("GET", path);
  if (me !== visit) return;
  show(chat.title,
    h("nav", { className: "bar" }, h("a", { href: "#/agent" }, "← All chats"), remove),
    h("header", { className: "bar" }, heading(chat.title)),
    h("div", { className: "stack" }, log, approvals, problem, h("div", { className: "row" }, status, stop), form));
  draw(chat);
}

async function route() {
  const [, page, id] = window.location.hash.match(/^#\/(part|agent)(?:\/([^/]+))?$/) ?? [];
  try {
    if (page === "agent") await (id ? showChat(id) : showAgent());
    else await (id ? showPart(id) : showLibrary());
  } catch (error) {
    show("Problem", h("nav", { className: "bar" }, h("a", { href: "#/" }, "← All parts")), heading("This page can't be shown"), h("p", {}, error.message));
  }
}

window.addEventListener("hashchange", route);
route();

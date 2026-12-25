// The phone page: a remote control for the display, and its settings.
"use strict";

const $ = (id) => document.getElementById(id);
let settings = { home: null, stations: [], places: [] };
let selection = null;
let open = -1; // which station is being edited

// ------------------------------------------------------------------ helpers

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children);
  return node;
}

async function api(method, path, body) {
  let r;
  try {
    r = await fetch(path, {
      method,
      cache: "no-store",
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new Error("Can't reach the display. Is your phone on the same Wi-Fi?");
  }
  const data = r.status === 204 || r.status === 202 ? null : await r.json().catch(() => null);
  if (!r.ok) throw new Error(typeof data?.detail === "string" ? data.detail : "That didn't work. Try again.");
  return data;
}

let toastTimer = 0;
function toast(text, undo) {
  const [message, button] = $("toast").children;
  message.textContent = text;
  button.hidden = !undo;
  button.onclick = () => { $("toast").hidden = true; undo(); };
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, undo ? 8000 : 4000);
}

function note(id, text, bad = false) {
  $(id).textContent = text;
  $(id).classList.toggle("bad", bad);
}

const nameOf = (s) => s.label || s.station_name;

function walkText(minutes) {
  if (minutes < 60) return `${Math.max(1, minutes)} min walk`;
  return `${Math.floor(minutes / 60)} hr ${minutes % 60 ? `${minutes % 60} min ` : ""}walk`;
}

function paint(node, line) {
  if (!line) return;
  node.style.setProperty("--line", line.colour);
  node.style.setProperty("--on-line", line.text_colour);
}

// ------------------------------------------------------------------- remote

async function loadSelection() {
  selection = await api("GET", "/api/selection");
  renderRemote();
}

async function choose(body) {
  try {
    selection = await api("PUT", "/api/selection", body);
    renderRemote();
  } catch (error) {
    toast(error.message);
  }
}

function renderRemote() {
  const { station, line } = selection;
  const sign = $("sign");
  sign.removeAttribute("style");
  paint(sign, line);
  $("sign-station").textContent = station ? station.name : "No stations yet";
  $("sign-line").textContent = !station ? "Add one in the Stations tab" : line ? `${line.name} only` : "All lines";
  document.querySelectorAll("[data-press]").forEach((b) => { b.disabled = !station; });

  const lines = station && station.lines.length > 1 ? [null, ...station.lines] : station?.lines || [];
  $("remote-lines").replaceChildren(...lines.map((l) => {
    const button = el("button", { type: "button", textContent: l ? l.name : "All" });
    const on = (line?.id || null) === (l?.id || null) || lines.length === 1;
    button.setAttribute("aria-pressed", on);
    paint(button, l);
    button.onclick = () => choose({ line: l ? l.id : null });
    return button;
  }));

  $("remote-stations").replaceChildren(...settings.stations.map((s, index) => {
    const current = index === selection.favourite_index;
    const row = el("button", { type: "button", className: "row", disabled: Boolean(s.error) },
      el("span", { className: "name", textContent: nameOf(s) }),
      el("span", { className: current ? "side on" : "side", textContent: current ? "Showing" : "" }));
    row.setAttribute("aria-current", current);
    row.onclick = () => choose({ favourite: index });
    return el("li", {}, row);
  }));
}

document.querySelectorAll("[data-press]").forEach((button) => {
  button.onclick = () => api("POST", `/api/input/${button.dataset.press}`).catch((e) => toast(e.message));
});

// ----------------------------------------------------------------- stations

const toConfig = ({ id, name, label, lines }) => ({ id, name, label, lines });

function apply(next) {
  settings = next;
  renderStations();
  renderPlaces();
  renderHome();
  if (selection) renderRemote();
}

let saving = Promise.resolve();
// One save at a time, each starting from the result of the one before.
function saveStations(change, done, undoable = false) {
  saving = saving.then(async () => {
    const before = settings.stations.map(toConfig);
    try {
      apply(await api("PUT", "/api/settings/stations", change(settings.stations).map(toConfig)));
      await loadSelection();
      if (done) toast(done, undoable ? () => saveStations(() => before) : null);
    } catch (error) {
      renderStations();
      toast(error.message);
    }
  });
  return saving;
}

function renderStations() {
  const list = $("stations");
  if (!settings.stations.length) {
    list.replaceChildren(el("li", {}, el("p", { className: "note", textContent: "No stations yet. Search for one above." })));
    return;
  }
  list.replaceChildren(...settings.stations.map((s, index) => {
    const side = s.error ? "Problem" : s.walk_minutes != null ? walkText(s.walk_minutes) : "";
    const row = el("button", { type: "button", className: "row" },
      el("span", { className: "name", textContent: nameOf(s) }),
      el("span", { className: "side", textContent: side }));
    row.setAttribute("aria-expanded", index === open);
    row.onclick = () => { open = open === index ? -1 : index; renderStations(); };
    const item = el("li", {}, row);
    if (index === open) item.append(editor(s, index));
    return item;
  }));
}

function editor(s, index) {
  const box = el("div", { className: "editor" });
  if (s.error) box.append(el("p", { className: "note bad", textContent: s.error }));
  const id = `label-${index}`;
  const label = el("input", { id, value: s.label || "", maxLength: 40, placeholder: s.station_name });
  label.onchange = () => {
    const value = label.value.trim() || null;
    saveStations((all) => all.map((x, i) => (i === index ? { ...x, label: value } : x)), "Name saved");
  };
  box.append(el("label", { htmlFor: id, textContent: "Name on the display" }), label);

  if (s.all_lines.length > 1) {
    const chosen = new Set(s.lines?.length ? s.lines : s.all_lines.map((l) => l.id));
    const chips = el("div", { className: "chips" });
    for (const line of s.all_lines) {
      const chip = el("button", { type: "button", textContent: line.name });
      chip.setAttribute("aria-pressed", chosen.has(line.id));
      if (chosen.has(line.id)) paint(chip, line);
      chip.onclick = () => {
        chosen.has(line.id) ? chosen.delete(line.id) : chosen.add(line.id);
        if (!chosen.size) return toast("Keep at least one line"), renderStations();
        const lines = chosen.size === s.all_lines.length ? null : s.all_lines.map((l) => l.id).filter((l) => chosen.has(l));
        saveStations((all) => all.map((x, i) => (i === index ? { ...x, lines } : x)));
      };
      chips.append(chip);
    }
    box.append(el("label", { textContent: "Lines to show" }), chips);
  }

  const move = (to) => {
    open = to;
    saveStations((all) => {
      const next = [...all];
      next.splice(to, 0, ...next.splice(index, 1));
      return next;
    });
  };
  const up = el("button", { type: "button", textContent: "Move up", disabled: index === 0 });
  const down = el("button", { type: "button", textContent: "Move down", disabled: index === settings.stations.length - 1 });
  const remove = el("button", { type: "button", textContent: "Remove" });
  up.onclick = () => move(index - 1);
  down.onclick = () => move(index + 1);
  remove.onclick = () => {
    open = -1;
    saveStations((all) => all.filter((_, i) => i !== index), `${nameOf(s)} removed`, true);
  };
  box.append(el("div", { className: "moves" }, up, down, remove));
  return box;
}

let searchTimer = 0;
let searchCount = 0;
$("search").oninput = () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(search, 350);
};

async function search() {
  const mine = ++searchCount;
  const q = $("search").value.trim();
  if (q.length < 2) {
    $("results").replaceChildren();
    return note("search-note", "");
  }
  note("search-note", "Searching");
  let found;
  try {
    found = await api("GET", `/api/stations/search?q=${encodeURIComponent(q)}`);
  } catch (error) {
    if (mine === searchCount) note("search-note", error.message, true);
    return;
  }
  if (mine !== searchCount) return; // typed more since
  note("search-note", found.length ? "" : `No Tube, Overground, Elizabeth line, DLR or tram station matches “${q}”.`);
  $("results").replaceChildren(...found.slice(0, 8).map((s) => {
    const row = el("button", { type: "button", className: "row" },
      el("span", { className: "name", textContent: s.name }), el("span", { className: "side on", textContent: "Add" }));
    row.onclick = () => {
      $("search").value = "";
      $("results").replaceChildren();
      saveStations((all) => [...all, { id: s.id, name: null, label: null, lines: null }], `${s.name} added`);
    };
    return el("li", {}, row);
  }));
}

// ----------------------------------------------------------------- journeys

const POSTCODE = /^[a-z]{1,2}\d[a-z\d]?\s*\d[a-z]{2}$/i;

function renderPlaces() {
  const saved = settings.places.map((p) => ({ id: `place:${p.name}`, name: p.name, saved: true }));
  const taken = new Set(settings.places.map((p) => p.to));
  const others = settings.stations.filter((s) => s.id && !taken.has(s.id)).map((s) => ({ id: s.id, name: nameOf(s) }));
  const rows = [...saved, ...others].map((place) => {
    const go = el("button", { type: "button", className: "row" }, el("span", { className: "name", textContent: place.name }));
    go.onclick = () => plan(place);
    const row = el("div", { className: "pair" }, go);
    if (place.saved) {
      const remove = el("button", { type: "button", className: "quiet", textContent: "Remove" });
      remove.setAttribute("aria-label", `Remove ${place.name}`);
      remove.onclick = () => {
        const before = settings.places;
        savePlaces(before.filter((p) => p.name !== place.name), `${place.name} removed`, () => savePlaces(before));
      };
      row.append(remove);
    }
    return el("li", {}, row);
  });
  if (!rows.length) rows.push(el("li", {}, el("p", { className: "note", textContent: "Look up a journey, then save it here." })));
  $("places").replaceChildren(...rows);
}

async function savePlaces(places, done, undo) {
  try {
    apply(await api("PUT", "/api/settings/places", places));
    if (done) toast(done, undo);
    return true;
  } catch (error) {
    toast(error.message);
    return false;
  }
}

let whereTimer = 0;
let whereCount = 0;
$("where").oninput = () => {
  clearTimeout(whereTimer);
  whereTimer = setTimeout(findWhere, 350);
};
$("journey-form").onsubmit = (e) => {
  e.preventDefault();
  clearTimeout(whereTimer);
  findWhere(true);
};

async function findWhere(go = false) {
  const mine = ++whereCount;
  const text = $("where").value.trim();
  $("where-results").replaceChildren();
  note("journey-note", "");
  if (text.length < 2) return;
  if (POSTCODE.test(text)) {
    if (go) plan({ id: text, name: text.toUpperCase() });
    else note("journey-note", "Press Go for this postcode");
    return;
  }
  let found;
  try {
    found = await api("GET", `/api/stations/search?q=${encodeURIComponent(text)}`);
  } catch (error) {
    if (mine === whereCount) note("journey-note", error.message, true);
    return;
  }
  if (mine !== whereCount) return;
  if (!found.length) return note("journey-note", `No station matches “${text}”. For anywhere else, use its postcode.`);
  if (go && found.length === 1) return plan(found[0]);
  $("where-results").replaceChildren(...found.slice(0, 6).map((s) => {
    const row = el("button", { type: "button", className: "row" }, el("span", { className: "name", textContent: s.name }));
    row.onclick = () => plan(s);
    return el("li", {}, row);
  }));
}

let planCount = 0;
async function plan(place) {
  const mine = ++planCount;
  whereCount += 1;
  $("where").value = "";
  $("where").blur();
  $("where-results").replaceChildren();
  $("journey").replaceChildren();
  note("journey-note", `Asking TfL about ${place.name}`);
  scrollTo(0, 0);
  let result;
  try {
    result = await api("GET", `/api/journeys?to=${encodeURIComponent(place.id)}`);
  } catch (error) {
    if (mine === planCount) note("journey-note", error.message, true);
    return;
  }
  if (mine !== planCount) return;
  note("journey-note", "");
  const show = el("button", { type: "button", className: "primary", textContent: "Show on the display" });
  show.onclick = async () => {
    try {
      await api("POST", "/api/journeys/show", { to: place.id });
      toast("It's on the display");
    } catch (error) {
      toast(error.message);
    }
  };
  const actions = el("div", { className: "actions" }, show);
  if (!place.id.startsWith("place:") && !settings.places.some((p) => p.to === place.id)) {
    const save = el("button", { type: "button", textContent: "Save this place" });
    save.onclick = () => save.replaceWith(saveForm(place));
    actions.append(save);
  }
  $("journey").replaceChildren(el("h2", { textContent: `To ${result.name}` }), ...result.options.map(option), actions);
}

function saveForm(place) {
  const name = el("input", { maxLength: 30, value: POSTCODE.test(place.id) ? "" : place.name, required: true, id: "place-name" });
  const form = el("form", {},
    el("label", { htmlFor: "place-name", textContent: "Call it" }),
    el("div", { className: "field" }, name, el("button", { className: "primary", textContent: "Save" })));
  form.onsubmit = async (e) => {
    e.preventDefault();
    const places = [...settings.places, { name: name.value.trim(), to: place.id }];
    if (await savePlaces(places, `${name.value.trim()} saved`)) form.remove();
  };
  setTimeout(() => name.focus());
  return form;
}

function option(o) {
  const inHours = o.leave_in >= 60;
  const leave = o.day ? `Leave ${o.day} at ${o.leave}` : o.leave_in < 1 ? "Leave now" : inHours ? `Leave at ${o.leave}` : `Leave in ${o.leave_in} min`;
  const steps = o.steps.map((s) => {
    const text = el("div", {}, s.kind === "walk" ? `Walk to ${s.to}` : `${s.line_name} to ${s.to}`);
    const more = [s.kind === "train" && s.towards ? `Towards ${s.towards}` : "", s.stops ? `${s.stops} ${s.stops === 1 ? "stop" : "stops"}` : "", `${s.minutes} min`];
    text.append(el("small", { textContent: more.filter(Boolean).join(", ") }));
    if (s.problem) text.append(el("small", { className: "problem", textContent: s.problem }));
    const bar = el("i");
    if (s.colour) bar.style.setProperty("--line", s.colour);
    return el("li", {}, el("time", { textContent: s.departs }), bar, text);
  });
  steps.push(el("li", {}, el("time", { textContent: o.arrive }), el("i"), el("div", { textContent: "Arrive" })));
  return el("div", { className: "option" },
    el("h3", {}, leave, el("span", { textContent: `${o.minutes} min` })), el("ol", {}, ...steps));
}

// --------------------------------------------------------------------- home

function renderHome() {
  if (document.activeElement !== $("postcode")) $("postcode").value = settings.home || "";
  $("home-remove").hidden = !settings.home;
  $("walks").replaceChildren(...(settings.home ? settings.stations : []).map((s) =>
    el("li", {}, el("div", { className: "row" },
      el("span", { className: "name", textContent: nameOf(s) }),
      el("span", { className: "side", textContent: s.walk_minutes != null ? walkText(s.walk_minutes) : "Not known yet" })))));
}

$("home-form").onsubmit = async (e) => {
  e.preventDefault();
  $("postcode").blur();
  note("home-note", "Checking with TfL");
  try {
    apply(await api("PUT", "/api/settings/home", { postcode: $("postcode").value }));
    note("home-note", "Saved. The walk to each of your stations:");
    if (settings.stations.some((s) => s.walk_minutes == null)) setTimeout(loadSettings, 8000);
  } catch (error) {
    note("home-note", error.message, true);
  }
};
$("home-remove").onclick = async () => {
  try {
    apply(await api("DELETE", "/api/settings/home"));
    note("home-note", "Postcode removed.");
  } catch (error) {
    note("home-note", error.message, true);
  }
};

// -------------------------------------------------------------------- Wi-Fi

async function loadWifi() {
  let wifi;
  try {
    wifi = await api("GET", "/api/wifi");
  } catch (error) {
    return note("wifi-note", error.message, true);
  }
  $("wifi-controls").hidden = !wifi.available;
  if (!wifi.available) return note("wifi-note", "Wi-Fi can only be changed here when this runs on the Pi.");
  if (wifi.error) return note("wifi-note", wifi.error, true);
  const texts = {
    online: wifi.ssid ? `Connected to ${wifi.ssid}` : "Connected",
    hotspot: "Not connected. Pick your Wi-Fi below.",
    connecting: `Connecting to ${wifi.ssid}`,
  };
  note("wifi-note", texts[wifi.mode] || "Not connected");
  return wifi;
}

async function scan() {
  const button = $("wifi-scan");
  button.disabled = true;
  button.textContent = "Looking";
  try {
    const found = await api("GET", "/api/wifi/networks");
    const rows = found.map((n) => {
      const side = n.in_use ? "Connected" : n.signal >= 60 ? "Strong" : n.signal >= 35 ? "Fair" : "Weak";
      const row = el("button", { type: "button", className: "row" },
        el("span", { className: "name", textContent: n.ssid }),
        el("span", { className: n.in_use ? "side on" : "side", textContent: n.secure ? side : `${side}, open` }));
      row.onclick = () => pick(n.ssid);
      return el("li", {}, row);
    });
    const other = el("button", { type: "button", className: "row" }, el("span", { className: "name", textContent: "Other network" }));
    other.onclick = () => pick("");
    $("networks").replaceChildren(...rows, el("li", {}, other));
  } catch (error) {
    toast(error.message);
  }
  button.disabled = false;
  button.textContent = "Look again";
}
$("wifi-scan").onclick = scan;

function pick(ssid) {
  $("wifi-form").hidden = false;
  $("ssid").value = ssid;
  $("password").value = "";
  (ssid ? $("password") : $("ssid")).focus();
}

$("show-password").onchange = (e) => { $("password").type = e.target.checked ? "text" : "password"; };

$("wifi-form").onsubmit = async (e) => {
  e.preventDefault();
  try {
    await api("POST", "/api/wifi/connect", { ssid: $("ssid").value, password: $("password").value });
    $("wifi-form").hidden = true;
    note("wifi-note", "Connecting. This page may lose touch with the display: look at its screen to see how it went, " +
      "and put your phone back on your usual Wi-Fi.");
  } catch (error) {
    note("wifi-note", error.message, true);
  }
  $("password").value = "";
};

// --------------------------------------------------------------------- page

function show(tab) {
  for (const button of document.querySelectorAll("[data-tab]")) {
    const on = button.dataset.tab === tab;
    $(`tab-${button.dataset.tab}`).hidden = !on;
    on ? button.setAttribute("aria-current", "page") : button.removeAttribute("aria-current");
  }
  scrollTo(0, 0);
  if (tab === "setup") loadWifi().then((wifi) => { if (wifi && !$("networks").children.length) scan(); });
}
document.querySelectorAll("[data-tab]").forEach((b) => { b.onclick = () => show(b.dataset.tab); });

async function loadSettings() {
  try {
    const next = await api("GET", "/api/settings");
    // Don't pull a text box out from under someone who is typing.
    if (document.activeElement?.closest?.(".editor")) settings = next;
    else apply(next);
  } catch (error) {
    toast(error.message);
  }
}

(async () => {
  await loadSettings();
  await loadSelection().catch((error) => {
    $("sign-station").textContent = "Not connected";
    $("sign-line").textContent = error.message;
  });
  // Opened from the set-up hotspot: go straight to the Wi-Fi.
  const wifi = await api("GET", "/api/wifi").catch(() => null);
  if (wifi?.mode === "hotspot") show("setup");
  if (settings.home && settings.stations.some((s) => s.walk_minutes == null)) setTimeout(loadSettings, 6000);
})();

// Keep up with changes made on the display itself.
setInterval(() => {
  if (!document.hidden && !$("tab-remote").hidden) loadSelection().catch(() => {});
  if (!document.hidden && !$("tab-setup").hidden) api("GET", "/api/wifi").catch(() => {}); // keeps the hotspot open
}, 4000);

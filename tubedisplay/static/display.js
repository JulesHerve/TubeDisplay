// TubeDisplay front end. Polls /api/display, listens to /api/events for button
// presses, and renders the line diagram, the departure card and the ticker.
//
// URL options:  ?cards=3  departures to page through
//               ?span=2   stations either side on the diagram
//               ?poll=5   seconds between refreshes
//               ?kiosk=1  hide the mouse cursor
//               ?lite=1   plain ticker (no LED effect) for slow hardware
//               ?layout=compact|full  force a layout; by default screens
//                         480px wide or less get the compact layout
//               ?view=map  compact layout: start on the line map
//               ?cycle=15  compact layout: swap departures and map every
//                         15 seconds while nobody is pressing anything
"use strict";

const params = new URLSearchParams(location.search);
const CARDS = Math.max(1, +params.get("cards") || 3);
const SPAN = params.get("span") ?? "2";
const POLL_MS = Math.max(2, +params.get("poll") || 5) * 1000;
const IDLE_RESET_MS = 30000; // go back to the first train after this long
const TICKER_SPEED = 9; // ticker speed in --u per second
const COMPACT_TICKER_SPEED = 12;
const COMPACT_FETCH = 6; // departures to fetch for the compact list
const LAYOUT = params.get("layout"); // "compact", "full" or null for automatic
const CYCLE_MS = Math.max(0, +params.get("cycle") || 0) * 1000;

if (params.get("kiosk") === "1") document.body.classList.add("kiosk");
if (params.get("lite") === "1") document.body.classList.add("lite");

function wantsCompact() {
  return LAYOUT ? LAYOUT === "compact" : window.innerWidth <= 480;
}
let compact = wantsCompact();
document.body.classList.toggle("compact", compact);

// Size of --u in pixels (must match the CSS definitions).
function unitPx() {
  return Math.min(window.innerWidth / 100, window.innerHeight / (compact ? 75 : 62.5));
}

const $ = (id) => document.getElementById(id);
let data = null;
let page = 0;
let lastInteraction = 0;
let offline = false;
let tickerText = "";
let view = params.get("view") === "map" ? "map" : "departures"; // compact only

// ------------------------------------------------------------------ helpers

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
}

function chevron(direction) {
  const d = direction === "down" ? "M5 9l7 7 7-7" : "M5 15l7-7 7 7";
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", d);
  svg.appendChild(path);
  return svg;
}

function mix(hex, other, amount) {
  const a = hex.replace("#", "").match(/../g).map((h) => parseInt(h, 16));
  const b = other.replace("#", "").match(/../g).map((h) => parseInt(h, 16));
  return "#" + a.map((v, i) => Math.round(v * amount + b[i] * (1 - amount)).toString(16).padStart(2, "0")).join("");
}

function lineLabel(arrival) {
  const name = arrival.line_name.toUpperCase();
  const needsLine = ["tube", "overground"].includes(arrival.mode) && !/LINE$/.test(name);
  return needsLine ? `${name} LINE` : name;
}

function cleanLocation(text) {
  return (text || "").replace(/\s+platform\s+\S+$/i, "").trim();
}

function when(item) {
  return item.due ? "DUE" : `${item.minutes} MIN`;
}

function press(action) {
  lastInteraction = Date.now();
  fetch(`/api/input/${action}`, { method: "POST" }).catch(() => {});
}

function step(delta) {
  const count = data?.arrivals?.arrivals?.length || 0;
  if (count < 2) return;
  page = (page + delta + count) % count;
  lastInteraction = Date.now();
  render(true);
}

// ------------------------------------------------------------------- render

function setView(next, byUser = true) {
  view = next;
  if (byUser) lastInteraction = Date.now();
  render();
}

function toggleView(byUser = true) {
  setView(view === "map" ? "departures" : "map", byUser);
}

function render(animate = false) {
  if (!data) return;
  const arrivals = data.arrivals?.arrivals || [];
  if (page >= arrivals.length) page = 0;
  const arrival = arrivals[page];
  const selection = data.selection;
  const lineId = arrival?.line_id || selection.line?.id || Object.keys(data.diagrams)[0];
  const diagram = data.diagrams[lineId];
  const colour = arrival?.colour || diagram?.colour || "#3b3b3b";
  const onColour = arrival?.text_colour || diagram?.text_colour || "#ffffff";

  const root = document.documentElement.style;
  root.setProperty("--line", colour);
  root.setProperty("--on-line", onColour);
  root.setProperty("--bg", mix(colour, "#ffffff", 0.07));
  root.setProperty("--accent", onColour === "#FFFFFF" ? "#ffe14d" : mix(colour, "#000000", 0.35));

  document.body.classList.toggle("map", compact && view === "map");
  if (compact && view === "map") {
    renderMap(diagram, selection, arrival);
    renderTicker();
    return;
  }
  if (compact) {
    renderCompact(arrivals, arrival, animate);
    renderTicker();
    return;
  }
  renderDiagram(diagram, selection);
  renderCard(arrival, arrivals.length, animate);
  renderTicker();
}

function renderDiagram(diagram, selection) {
  const stops = $("stops");
  stops.replaceChildren();
  const stations = diagram
    ? diagram.stations
    : selection.station ? [{ name: selection.station.name, current: true }] : [];
  const trains = new Map((diagram?.trains || []).map((t) => [t.station_index, t]));

  stations.forEach((station, index) => {
    const row = el("div", station.current ? "stop current" : "stop");
    const head = el("div", "head");
    head.append(el("span", "dot"), el("span", "name", station.name));
    row.appendChild(head);

    if (station.current) {
      head.querySelector(".name").onclick = () => press("station-next");
      const parts = [];
      if (selection.station && selection.station.lines.length > 1) {
        parts.push(selection.line ? `${selection.line.name} only` : "All lines");
      }
      if (selection.favourite_count > 1 && selection.favourite_index != null) {
        parts.push(`Station ${selection.favourite_index + 1}/${selection.favourite_count}`);
      }
      if (parts.length) {
        const hint = el("div", "hint", parts.join(" · "));
        hint.onclick = () => press("line-next");
        row.appendChild(hint);
      }
    }
    const train = trains.get(index);
    if (train) {
      const pill = el("div", "train");
      pill.append(chevron(train.direction), `${when(train)} · ${train.destination}`);
      row.appendChild(pill);
    }
    stops.appendChild(row);
  });
  stops.style.gridTemplateRows = `repeat(${Math.max(stations.length, 1)}, 1fr)`;
  placeTrack($("track"), $("diagram"), "#stops .dot");
}

// The small-screen version of the diagram: name on one line, train below it.
function renderMap(diagram, selection, arrival) {
  const stops = $("c-stops");
  stops.replaceChildren();
  const stations = diagram
    ? diagram.stations
    : selection.station ? [{ name: selection.station.name, current: true }] : [];
  const trains = new Map((diagram?.trains || []).map((t) => [t.station_index, t]));

  stations.forEach((station, index) => {
    const row = el("div", station.current ? "c-stop current" : "c-stop");
    row.append(el("span", "c-dot"), el("span", "c-name", station.name));
    if (station.current) {
      const line = arrival ? lineLabel(arrival) : diagram ? diagram.line_name.toUpperCase() : "";
      const parts = [line];
      if (selection.favourite_count > 1 && selection.favourite_index != null) {
        parts.push(`${selection.favourite_index + 1}/${selection.favourite_count}`);
      }
      row.appendChild(el("span", "c-sub", parts.filter(Boolean).join(" · ")));
    }
    const train = trains.get(index);
    if (train) {
      const pill = el("span", "c-pill");
      pill.append(chevron(train.direction), el("span", null, `${when(train)} · ${train.destination}`));
      row.appendChild(pill);
    }
    stops.appendChild(row);
  });
  placeTrack($("c-track"), $("c-map"), "#c-stops .c-dot");
}

function placeTrack(track, container, dotSelector) {
  const dots = [...document.querySelectorAll(dotSelector)];
  if (dots.length < 2) { track.style.display = "none"; return; }
  const box = container.getBoundingClientRect();
  const first = dots[0].getBoundingClientRect();
  const last = dots[dots.length - 1].getBoundingClientRect();
  const top = first.top + first.height / 2 - box.top;
  const bottom = last.top + last.height / 2 - box.top;
  track.style.display = "block";
  track.style.top = `${top}px`;
  track.style.height = `${bottom - top}px`;
  track.style.left = `${first.left + first.width / 2 - box.left - track.offsetWidth / 2}px`;
}

function renderCard(arrival, count, animate) {
  const body = $("card-body");
  const destination = $("destination");
  const countEl = $("count");

  if (arrival) {
    $("tag").textContent = `${page === 0 ? "NEXT" : "THEN"} · ${lineLabel(arrival)}`;
    destination.textContent = arrival.destination;
    countEl.textContent = arrival.due ? "DUE" : String(arrival.minutes);
    countEl.classList.toggle("word", arrival.due);
    $("unit").textContent = arrival.due ? "" : "MIN";
    const location = cleanLocation(arrival.current_location) || arrival.platform || "";
    $("location").textContent = data.arrivals.stale ? "DATA DELAYED" : location;
  } else {
    $("tag").textContent = data.selection.line ? `${data.selection.line.name} only` : "NO TRAINS";
    destination.textContent = data.arrivals_error ? "UNAVAILABLE" : "NO DEPARTURES";
    countEl.textContent = "";
    $("unit").textContent = "";
    $("location").textContent = data.arrivals_error || "";
  }
  const len = destination.textContent.length;
  destination.classList.toggle("long", len > 15 && len <= 21);
  destination.classList.toggle("longer", len > 21);

  $("page").innerHTML = count ? `<b>${page + 1}</b> OF ${count}` : "";
  $("prev").disabled = $("next").disabled = count < 2;

  if (animate) {
    body.classList.remove("flip");
    void body.offsetWidth; // restart the animation
    body.classList.add("flip");
  }
}

function renderCompact(arrivals, arrival, animate) {
  const selection = data.selection;
  $("c-station").textContent = selection.station ? selection.station.name : "NO STATION";
  const filter = $("c-filter");
  const multiLine = selection.station && selection.station.lines.length > 1;
  filter.textContent = selection.line ? selection.line.name : multiLine ? "ALL" : "";
  filter.classList.toggle("on", Boolean(selection.line));

  const dest = $("c-dest");
  const count = $("c-count");
  if (arrival) {
    $("c-tag").textContent = `${page === 0 ? "NEXT" : "THEN"} · ${lineLabel(arrival)}`;
    dest.textContent = arrival.destination;
    count.textContent = arrival.due ? "DUE" : String(arrival.minutes);
    count.classList.toggle("word", arrival.due);
    $("c-unit").textContent = arrival.due ? "" : "MIN";
    const location = cleanLocation(arrival.current_location) || arrival.platform || "";
    $("c-loc").textContent = data.arrivals.stale ? "DATA DELAYED" : location;
  } else {
    $("c-tag").textContent = selection.line ? `${selection.line.name} only` : "NO TRAINS";
    dest.textContent = data.arrivals_error ? "UNAVAILABLE" : "NO DEPARTURES";
    count.textContent = "";
    $("c-unit").textContent = "";
    $("c-loc").textContent = data.arrivals_error || "";
  }
  // Big destination unless it needs more than two lines.
  dest.classList.remove("small");
  dest.style.maxHeight = "none";
  const tooTall = dest.scrollHeight > parseFloat(getComputedStyle(dest).fontSize) * 2.5;
  dest.style.maxHeight = "";
  dest.classList.toggle("small", tooTall);

  const list = $("c-list");
  list.replaceChildren();
  arrivals.forEach((a, index) => {
    if (index === page) return;
    const row = el("li");
    row.style.setProperty("--row", a.colour);
    row.append(el("span", "c-time", when(a)), el("span", "c-row-dest", a.destination));
    row.onclick = () => { page = index; lastInteraction = Date.now(); render(true); };
    list.appendChild(row);
  });

  if (animate) {
    const card = $("c-next");
    card.classList.remove("flip");
    void card.offsetWidth;
    card.classList.add("flip");
  }
}

function tickerMessage() {
  if (offline) return "CONNECTION LOST · RETRYING";
  const status = data?.status;
  if (!status) return "LINE STATUS UNAVAILABLE";
  const problems = status.lines.filter((l) => l.category !== "good");
  if (!problems.length) return "GOOD SERVICE ON ALL LINES";
  return problems
    .map((l) => {
      const reason = (l.reason || "").replace(/^[^:]{1,40}:\s*/, "");
      return `${l.name.toUpperCase()}: ${reason || l.status}`;
    })
    .join("   ·   ");
}

function renderTicker() {
  const text = tickerMessage();
  if (text === tickerText) return;
  tickerText = text;
  const track = $("ticker-track");
  track.replaceChildren(el("span", null, text), el("span", null, text));
  const speed = unitPx() * (compact ? COMPACT_TICKER_SPEED : TICKER_SPEED); // px per second
  const distance = track.firstChild.getBoundingClientRect().width;
  track.style.setProperty("--shift", `-${distance}px`);
  track.style.animation = "none";
  void track.offsetWidth;
  track.style.animation = `scroll ${distance / speed}s linear infinite`;
}

// ------------------------------------------------------------------ network

async function load() {
  try {
    const limit = compact ? Math.max(CARDS, COMPACT_FETCH) : CARDS;
    const r = await fetch(`/api/display?limit=${limit}&disrupted=true&span=${SPAN}`, { cache: "no-store" });
    if (!r.ok) throw new Error(r.status);
    data = await r.json();
    offline = false;
  } catch {
    offline = true;
  }
  if (Date.now() - lastInteraction > IDLE_RESET_MS) page = 0;
  if (data) render();
  else renderTicker();
}

function listen() {
  const events = new EventSource("/api/events");
  events.onmessage = (message) => {
    const event = JSON.parse(message.data);
    if (event.type === "page") step(event.step);
    if (event.type === "view" && compact) toggleView();
    if (event.type === "selection") { page = 0; load(); }
  };
}

// -------------------------------------------------------------------- input

$("prev").onclick = () => step(-1);
$("next").onclick = () => step(1);
$("tag").onclick = () => press("line-next");
$("c-station").onclick = () => press("station-next");
$("c-filter").onclick = () => press("line-next");
$("c-next").onclick = () => step(1);
$("c-mapbtn").onclick = () => setView("map");
$("c-map").onclick = () => setView("departures");

let touchX = null;
$("card").addEventListener("touchstart", (e) => { touchX = e.touches[0].clientX; }, { passive: true });
$("card").addEventListener("touchend", (e) => {
  if (touchX == null) return;
  const dx = e.changedTouches[0].clientX - touchX;
  if (Math.abs(dx) > 40) step(dx < 0 ? 1 : -1);
  touchX = null;
});

// Keyboard: works with a USB keypad or macro pad as well.
document.addEventListener("keydown", (e) => {
  const map = {
    ArrowLeft: () => step(-1),
    ArrowRight: () => step(1),
    ArrowUp: () => press("station-prev"),
    ArrowDown: () => press("station-next"),
    Enter: () => press("line-next"),
    " ": () => press("line-next"),
    l: () => press("line-next"),
    m: () => compact && toggleView(),
    s: () => press("station-next"),
  };
  if (map[e.key]) { e.preventDefault(); map[e.key](); }
});

window.addEventListener("resize", () => {
  tickerText = "";
  const nowCompact = wantsCompact();
  if (nowCompact !== compact) {
    compact = nowCompact;
    document.body.classList.toggle("compact", compact);
    load(); // the layouts fetch different amounts of data
  } else {
    render();
  }
});

document.fonts.ready.then(() => { load(); listen(); setInterval(load, POLL_MS); });

if (CYCLE_MS) {
  setInterval(() => {
    if (compact && data && Date.now() - lastInteraction > IDLE_RESET_MS) toggleView(false);
  }, CYCLE_MS);
}

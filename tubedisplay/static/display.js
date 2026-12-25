// TubeDisplay front end for the OSOYOO 3.5" 480×320 screen. Polls /api/display,
// listens to /api/events for button presses, and shows the next train, the
// trains after it, and a ticker of line disruptions. Holding a finger on a
// train shows its next stops, and the arrow at the top right plans a journey.
//
// URL options:  ?poll=5   seconds between refreshes (the backend only asks
//                         TfL every 30s; this just keeps countdowns current)
//               ?kiosk=1  hide the mouse cursor
"use strict";

const params = new URLSearchParams(location.search);
const POLL_MS = Math.max(2, +params.get("poll") || 5) * 1000;
const FETCH = 6; // departures to fetch: the card pages through all of them
const IDLE_RESET_MS = 30000; // go back to the first train after this long
const TICKER_SPEED = 12; // --u per second
const HOLD_MS = 550;
const STOPS_PER_PAGE = 7;
const PLACES_PER_PAGE = 5;
const JOURNEY_MS = 180000; // a journey stays up this long, for reading and getting ready
const AMBER = "#ffb52e";

if (params.get("kiosk") === "1") document.body.classList.add("kiosk");

const $ = (id) => document.getElementById(id);
let data = null;
let page = 0;
let lastInteraction = 0;
let offline = false;
let tickerText = "";
let theme = "";

// ------------------------------------------------------------------ helpers

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
}

// Size of --u in pixels (must match the CSS).
function unitPx() {
  return Math.min(window.innerWidth / 100, window.innerHeight / 66.667);
}

function lineLabel(arrival) {
  const name = arrival.line_name.toUpperCase();
  const needsLine = ["tube", "overground"].includes(arrival.mode) && !/LINE$/.test(name);
  return needsLine ? `${name} LINE` : name;
}

function cleanLocation(text) {
  return (text || "").replace(/\s+platform\s+\S+$/i, "").trim();
}

const ICONS = {
  walk: "M13.5 5.5a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM9.8 8.9 7 23h2.1l1.8-8 2.1 2v6h2v-7.5l-2.1-2 .6-3A7.3 7.3 0 0 0 19 13v-2a5 5 0 0 1-4.3-2.4l-1-1.6c-.5-.8-1.4-1.2-2.3-.9L6 8.3V13h2V9.6l1.8-.7Z",
  route: "m21.700 11.300-9-9a1 1 0 0 0-1.400 0l-9 9a1 1 0 0 0 0 1.400l9 9a1 1 0 0 0 1.400 0l9-9a1 1 0 0 0 0-1.400ZM14 14.500V12h-4v3H8v-4a1 1 0 0 1 1-1h5V7.500l3.500 3.500L14 14.500Z",
  crowd: "M12 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7Zm0 1.5c-3.3 0-6.5 1.700-6.5 4.5v3h13v-3c0-2.8-3.200-4.5-6.5-4.5ZM4.5 11a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Zm15 0a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5ZM4 12.5c-2.2.2-4 1.5-4 3.5v2h3.5v-1.5c0-1.5.6-2.900 1.700-4Zm16 0-1.200 0c1.100 1.100 1.700 2.5 1.700 4V18H24v-2c0-2-1.8-3.3-4-3.5Z",
};

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", ICONS[name]);
  svg.append(path);
  return svg;
}

// "Westbound" from "Westbound - Platform 13", when the number is shown elsewhere.
function platformSide(arrival) {
  if (!arrival.platform || /unknown/i.test(arrival.platform)) return "";
  return arrival.platform_number ? arrival.platform.replace(/(\s*-\s*)?(platform\s+)?\w+$/i, "") : arrival.platform;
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

function setTheme(colour, onColour) {
  const key = colour + onColour;
  if (key === theme) return; // changing a root variable restyles everything
  theme = key;
  const root = document.documentElement.style;
  root.setProperty("--line", colour);
  root.setProperty("--on-line", onColour);
}

function render(animate = false) {
  if (!data) return;
  const selection = data.selection;
  const arrivals = data.arrivals?.arrivals || [];
  if (page >= arrivals.length) page = 0;
  const arrival = arrivals[page];
  const line = selection.line || selection.station?.lines[0];
  setTheme(arrival?.colour || line?.colour || "#3b3b3b", arrival?.text_colour || line?.text_colour || "#ffffff");

  $("station").textContent = selection.station ? selection.station.name : "NO STATION";
  const filter = $("filter");
  const multiLine = selection.station && selection.station.lines.length > 1;
  filter.textContent = selection.line ? selection.line.name : multiLine ? "ALL" : "";
  filter.classList.toggle("on", Boolean(selection.line));

  const dest = $("dest");
  const count = $("count");
  if (arrival) {
    $("tag").textContent = `${page === 0 ? "NEXT" : "THEN"} · ${lineLabel(arrival)}`;
    dest.textContent = arrival.destination;
    count.textContent = arrival.due ? "DUE" : String(arrival.minutes);
    count.classList.toggle("word", arrival.due);
    $("unit").textContent = arrival.due ? "" : "MIN";
    const location = cleanLocation(arrival.current_location) || platformSide(arrival);
    $("platform").textContent = arrival.platform_number ? `PLAT ${arrival.platform_number}` : "";
    $("loc").textContent = data.arrivals.stale ? "DATA DELAYED" : location;
  } else {
    $("tag").textContent = selection.line ? `${selection.line.name} only` : "NO TRAINS";
    dest.textContent = !selection.station ? "ADD A STATION" : data.arrivals_error ? "UNAVAILABLE" : "NO DEPARTURES";
    $("platform").textContent = "";
    count.textContent = "";
    $("unit").textContent = "";
    $("loc").textContent = data.arrivals_error || "";
  }
  // Big destination unless it needs more than two lines.
  dest.classList.remove("small");
  dest.style.maxHeight = "none";
  const tooTall = dest.scrollHeight > parseFloat(getComputedStyle(dest).fontSize) * 2.5;
  dest.style.maxHeight = "";
  dest.classList.toggle("small", tooTall);

  const rows = [];
  arrivals.forEach((a, index) => {
    if (index === page) return;
    const row = el("li");
    row.style.setProperty("--row", a.colour);
    row.dataset.index = index;
    row.append(el("span", "time", when(a)), el("span", "row-dest", a.destination));
    if (a.platform_number) row.append(el("span", "row-platform", `P${a.platform_number}`));
    row.onclick = () => { page = index; lastInteraction = Date.now(); render(true); };
    rows.push(row);
  });
  $("list").replaceChildren(...rows);

  if (animate) {
    const card = $("next");
    card.classList.remove("flip");
    void card.offsetWidth; // restart the animation
    card.classList.add("flip");
  }
  renderStrip();
  renderTicker();
  renderWifi();
}

function walkTime(minutes) {
  if (minutes < 60) return `${Math.max(1, minutes)} MIN`;
  return `${Math.floor(minutes / 60)} HR ${minutes % 60 || ""}`.trim();
}

function renderStrip() {
  const info = data.info || {};
  const items = [];
  if (info.walk_minutes != null) items.push(["walk", walkTime(info.walk_minutes)]);
  if (info.crowding) items.push(["crowd", info.crowding.level]);
  if (info.weather) items.push([null, `${info.weather.temperature}° ${info.weather.next || info.weather.now}`]);
  $("strip").replaceChildren(...items.map(([name, text]) => {
    const item = el("span");
    if (name) item.append(icon(name));
    item.append(text);
    return item;
  }));
}

function tickerMessage() {
  if (offline) return "CONNECTION LOST · RETRYING";
  const status = data?.status;
  if (!status) return "LINE STATUS UNAVAILABLE";
  const messages = status.lines
    .filter((l) => l.category !== "good")
    .map((l) => {
      const reason = (l.reason || "").replace(/^[^:]{1,40}:\s*/, "");
      return `${l.name.toUpperCase()}: ${reason || l.status}`;
    });
  if (!messages.length) messages.push("GOOD SERVICE ON ALL LINES");
  // Closures in the coming week on this station's lines.
  for (const closure of data.info?.planned || []) messages.push(`COMING UP: ${closure.text}`);
  return messages.join("   ·   ");
}

// The ticker is rebuilt only when its text changes; otherwise the running
// animation is left alone.
function renderTicker() {
  const text = tickerMessage();
  if (text === tickerText) return;
  tickerText = text;
  const track = $("ticker-track");
  track.replaceChildren(el("span", null, text), el("span", null, text));
  const distance = track.firstChild.getBoundingClientRect().width;
  track.style.setProperty("--shift", `-${distance}px`);
  track.style.animation = "none";
  void track.offsetWidth;
  // Move in whole steps of about 2 screen pixels, like the columns of an LED
  // sign: it looks right, and the browser draws far fewer frames.
  const steps = Math.max(1, Math.round(distance / (2 * unitPx() / 4.8)));
  track.style.animation = `scroll ${distance / (unitPx() * TICKER_SPEED)}s steps(${steps}) infinite`;
}

// ----------------------------------------------------------------- overlay

// What covers the board: {render, tap, idle}, or null. `idle` is how long it
// stays without being touched. Wi-Fi set-up is separate: it stays until done.
let panel = null;

function openPanel(next) {
  if (wifiShown) return false;
  panel = { idle: IDLE_RESET_MS, ...next };
  lastInteraction = Date.now();
  panel.render();
  return true;
}

function closeOverlay() {
  panel = null;
  $("overlay").hidden = true;
}

function showOverlay(colour, onColour, ...children) {
  const overlay = $("overlay");
  overlay.style.setProperty("--row", colour);
  overlay.style.setProperty("--on-row", onColour);
  overlay.replaceChildren(...children);
  overlay.hidden = false;
}

function heading(left, right) {
  const header = el("header");
  header.append(el("b", null, left));
  if (right) header.append(el("span", null, right));
  return header;
}

function message(text) {
  const body = el("div", "message");
  body.append(el("p", null, text));
  return body;
}

$("overlay").onclick = () => {
  if (!panel) return;
  lastInteraction = Date.now();
  panel.tap();
};

// -- a train's next stops

let stops = null;

async function openStops(arrival) {
  const mine = { arrival, train: null, error: "", page: 0 };
  stops = mine;
  if (!openPanel({ render: renderStops, tap: tapStops })) return;
  const showing = panel;
  try {
    const r = await fetch(`/api/trains/${encodeURIComponent(arrival.id)}/stops`);
    if (r.status === 404) throw new Error("THIS TRAIN HAS LEFT THE BOARD");
    if (!r.ok) throw new Error("COULDN'T REACH TFL");
    mine.train = await r.json();
    if (!mine.train.stops.length) mine.error = "TFL HASN'T GIVEN STOPS FOR THIS TRAIN";
  } catch (error) {
    mine.error = error instanceof TypeError ? "COULDN'T LOAD THE STOPS" : error.message;
  }
  if (panel === showing) renderStops();
}

function renderStops() {
  const { arrival, train, error, page: at } = stops;
  const all = train?.stops || [];
  let body;
  if (error || !train) {
    body = message(error || "LOADING STOPS");
  } else {
    body = el("ol", "stops");
    for (const stop of all.slice(at * STOPS_PER_PAGE, (at + 1) * STOPS_PER_PAGE)) {
      const row = el("li");
      row.append(el("time", null, stop.time), el("span", null, stop.name), el("em", null, `${stop.minutes} MIN`));
      body.append(row);
    }
  }
  const pages = Math.ceil(all.length / STOPS_PER_PAGE);
  const footer = el("footer");
  footer.append(el("span", null, at + 1 < pages ? "TAP FOR MORE STOPS" : "TAP TO CLOSE"));
  if (pages > 1) footer.append(el("span", null, `${at + 1}/${pages}`));
  showOverlay(arrival.colour, arrival.text_colour, heading(arrival.destination, when(arrival)), body, footer);
}

function tapStops() {
  if ((stops.page + 1) * STOPS_PER_PAGE < (stops.train?.stops.length || 0)) {
    stops.page += 1;
    renderStops();
  } else {
    closeOverlay();
  }
}

// -- where to?

async function openPlanner() {
  const where = { places: null, error: "", page: 0 };
  if (!openPanel({ render: () => renderWhere(where), tap: () => {} })) return;
  const mine = panel;
  try {
    const r = await fetch("/api/journeys/destinations", { cache: "no-store" });
    if (!r.ok) throw new Error();
    where.places = await r.json();
    if (!where.places.length) where.error = "ADD SOME PLACES ON THE PHONE PAGE";
  } catch {
    where.error = "COULDN'T LOAD YOUR PLACES";
  }
  if (panel === mine) renderWhere(where);
}

function renderWhere(where) {
  const header = heading("WHERE TO?");
  const close = el("span", "close", "×");
  close.onclick = (e) => { e.stopPropagation(); closeOverlay(); };
  header.append(close);
  if (where.error || !where.places) {
    return showOverlay(AMBER, "#000", header, message(where.error || "LOADING"));
  }
  const all = where.places;
  const size = all.length > PLACES_PER_PAGE ? PLACES_PER_PAGE - 1 : PLACES_PER_PAGE;
  const list = el("ol", "places");
  for (const place of all.slice(where.page * size, (where.page + 1) * size)) {
    const row = el("li");
    row.append(el("span", null, place.name));
    row.onclick = (e) => { e.stopPropagation(); planTo(place); };
    list.append(row);
  }
  if (all.length > size) {
    const pages = Math.ceil(all.length / size);
    const row = el("li", "more");
    row.append(el("span", null, "MORE PLACES"), `${where.page + 1}/${pages}`);
    row.onclick = (e) => {
      e.stopPropagation();
      lastInteraction = Date.now();
      where.page = (where.page + 1) % pages;
      renderWhere(where);
    };
    list.append(row);
  }
  showOverlay(AMBER, "#000", header, list);
}

async function planTo(place) {
  let text = "ASKING TFL";
  openPanel({
    render: () => showOverlay(AMBER, "#000", heading(place.name), message(text)),
    tap: closeOverlay,
  });
  const mine = panel;
  try {
    const r = await fetch(`/api/journeys?to=${encodeURIComponent(place.id)}`, { cache: "no-store" });
    const body = await r.json().catch(() => null);
    if (panel !== mine) return;
    if (r.ok) return openJourney(body);
    text = r.status === 503 || !body?.detail ? "COULDN'T REACH TFL" : body.detail;
  } catch {
    text = "COULDN'T LOAD THE JOURNEY";
  }
  if (panel === mine) mine.render();
}

// -- a journey: each way of getting there, one tap apart

function openJourney(plan) {
  // Split each way's steps into screenfuls: a train takes two lines of text.
  const pages = [];
  for (const option of plan.options) {
    let room = 0;
    for (const step of option.steps) {
      const height = step.kind === "train" ? 13 : 7;
      if (room < height) {
        pages.push({ option, steps: [] });
        room = 48;
      }
      pages.at(-1).steps.push(step);
      room -= height;
    }
  }
  const view = { plan, pages, page: 0, at: Date.now() };
  openPanel({
    idle: JOURNEY_MS,
    render: () => renderJourney(view),
    tap: () => {
      if (view.page + 1 >= pages.length) return closeOverlay();
      view.page += 1;
      renderJourney(view);
    },
  });
}

function leaveText(option, at) {
  if (option.day) return `${option.day} ${option.leave}`;
  const minutes = option.leave_in - Math.floor((Date.now() - at) / 60000);
  if (minutes < -1) return `LEFT AT ${option.leave}`;
  if (minutes < 1) return "LEAVE NOW";
  return minutes < 60 ? `LEAVE IN ${minutes} MIN` : `LEAVE AT ${option.leave}`;
}

function renderJourney({ plan, pages, page: index, at }) {
  const { option, steps } = pages[index];
  const list = el("ol", "steps");
  for (const step of steps) {
    const row = el("li", step.kind);
    const text = el("div");
    if (step.kind === "train") {
      row.style.setProperty("--row", step.colour);
      const line = step.line_name.replace(/ line$/i, "");
      const towards = step.towards ? ` TOWARDS ${step.towards.replace(/terminals? /i, "T")}` : "";
      text.append(el("p", step.problem ? "problem" : "side", step.problem ? `${line}: ${step.problem}` : line + towards));
    }
    const place = step.to.replace("King's Cross St. Pancras", "King's Cross"); // the one that doesn't fit
    const to = el("p", null, step.kind === "walk" ? `WALK TO ${place}` : `TO ${place}`);
    const last = el("div", "last");
    last.append(to, el("em", null, `${step.minutes} MIN`));
    text.append(last);
    row.append(el("time", null, step.departs), el("i"), text);
    list.append(row);
  }
  const more = index + 1 < pages.length;
  const footer = el("footer");
  footer.append(
    el("span", null, `ARRIVE ${option.arrive} · ${option.minutes} MIN`),
    el("span", null, more ? `MORE ${index + 1}/${pages.length}` : "CLOSE"));
  showOverlay(AMBER, "#000", heading(plan.name, leaveText(option, at)), list, footer);
}

// -- the voice assistant (runs separately; it tells us what it is doing)

function onVoice({ state, text }) {
  if (state === "idle") {
    if (panel?.voice) closeOverlay();
    return;
  }
  const words = { listening: "LISTENING", thinking: "ASKING TFL" };
  const body = message(state === "listening" ? "SAY WHERE YOU WANT TO GO" : text);
  if (words[state]) body.prepend(el("strong", null, words[state]));
  openPanel({
    voice: true,
    render: () => showOverlay(AMBER, "#000", heading("HEY TUBE"), body),
    tap: closeOverlay,
  });
}

// -- Wi-Fi set-up

let wifiShown = "";

function renderWifi() {
  const wifi = data.wifi;
  const key = wifi ? JSON.stringify(wifi) : "";
  if (key === wifiShown) return;
  wifiShown = key;
  if (!wifi) return closeOverlay();
  panel = null;
  const line = (text, exact) => {
    const p = el("p", null, text);
    if (exact) p.append(el("strong", null, exact));
    return p;
  };
  const body = el("div", "message");
  if (wifi.error) {
    const p = line(wifi.error);
    p.className = "error";
    body.append(p);
  }
  if (wifi.mode === "hotspot") {
    body.append(
      line("1. Join this Wi-Fi on your phone", wifi.hotspot_ssid),
      line("Password", wifi.hotspot_password),
      line("2. Then open in its browser", wifi.setup_url.replace("http://", "")));
  } else if (wifi.mode === "connecting") {
    body.append(line("Connecting to", wifi.ssid));
  } else if (!wifi.error) {
    body.append(line("Connected to", wifi.ssid || "the network"));
    if (wifi.setup_url) body.append(line("Settings page", wifi.setup_url.replace("http://", "")));
  }
  showOverlay(AMBER, "#000", heading("Wi-Fi set-up"), body);
}

// ------------------------------------------------------------------ network

let loading = false;
let again = false; // a refresh was asked for while one was running
let timer = 0;

// One request at a time, the next one scheduled after this one finishes, so
// a slow Pi or network never piles requests up.
async function load() {
  clearTimeout(timer);
  if (loading) { again = true; return; }
  loading = true;
  again = false;
  try {
    const r = await fetch(`/api/display?limit=${FETCH}&disrupted=true`, { cache: "no-store" });
    if (!r.ok) throw new Error(r.status);
    data = await r.json();
    offline = false;
  } catch {
    offline = true;
  }
  loading = false;
  const idle = Date.now() - lastInteraction;
  if (idle > (panel?.idle || IDLE_RESET_MS)) {
    page = 0;
    if (panel) closeOverlay();
  }
  if (data) render();
  if (panel?.idle === JOURNEY_MS) panel.render(); // count down to leaving
  else renderTicker();
  if (again) load(); // e.g. the station changed mid-request
  else if (!document.hidden) timer = setTimeout(load, POLL_MS);
}

// Stop polling while the page is hidden (e.g. a background tab on a computer).
document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });

function listen() {
  const events = new EventSource("/api/events");
  events.onmessage = (message) => {
    const event = JSON.parse(message.data);
    if (event.type === "page") step(event.step);
    if (event.type === "selection") { page = 0; if (panel) closeOverlay(); load(); }
    if (event.type === "journey") openJourney(event.plan);
    if (event.type === "voice") onVoice(event);
  };
}

// -------------------------------------------------------------------- input

$("station").onclick = () => press("station-next");
$("filter").onclick = () => press("line-next");
$("next").onclick = () => step(1);
$("plan").append(icon("route"));
$("plan").onclick = openPlanner;

// Hold a finger on a train for its next stops. The list is redrawn every few
// seconds, so this follows the finger, not the element under it.
let hold = null;
let held = false;

document.addEventListener("pointerdown", (e) => {
  held = false;
  cancelHold();
  const row = e.target.closest(".list li");
  const index = row ? +row.dataset.index : e.target.closest("#next") ? page : -1;
  const arrival = data?.arrivals?.arrivals?.[index];
  if (!arrival) return;
  hold = { x: e.clientX, y: e.clientY };
  hold.timer = setTimeout(() => { hold = null; held = true; openStops(arrival); }, HOLD_MS);
});

function cancelHold() {
  if (hold) clearTimeout(hold.timer);
  hold = null;
}

document.addEventListener("pointerup", cancelHold);
document.addEventListener("pointercancel", cancelHold);
// A resistive screen jitters, so allow some movement.
document.addEventListener("pointermove", (e) => {
  if (hold && Math.hypot(e.clientX - hold.x, e.clientY - hold.y) > unitPx() * 6) cancelHold();
});
// Lifting the finger after a hold isn't a tap.
document.addEventListener("click", (e) => { if (held) { held = false; e.stopPropagation(); } }, true);
document.addEventListener("contextmenu", (e) => e.preventDefault());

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
    s: () => press("station-next"),
    p: openPlanner,
  };
  if (map[e.key]) { e.preventDefault(); map[e.key](); }
});

window.addEventListener("resize", () => { tickerText = ""; render(); });

document.fonts.ready.then(() => { load(); listen(); });

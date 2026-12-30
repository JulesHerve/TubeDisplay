// The part of the display every city shares: it polls /api/display, listens to
// /api/events for button presses, and handles touch, the ticker, next stops and
// Wi-Fi set-up. CITY, from city.js, says what the train card, the rows and the
// header look like, and in what words. Holding a finger on a train shows its
// next stops.
//
// URL options:  ?poll=5   seconds between refreshes (the backend asks the city's
//                         API less often; this just keeps countdowns current)
//               ?kiosk=1  hide the mouse cursor
"use strict";

const params = new URLSearchParams(location.search);
const POLL_MS = Math.max(2, +params.get("poll") || 5) * 1000;
const FETCH = 8; // departures to fetch: the card pages through all of them
const IDLE_RESET_MS = 30000; // go back to the first train after this long
const TICKER_SPEED = 58; // design pixels per second
const HOLD_MS = 550;
const STOPS_PER_PAGE = 7;

if (params.get("kiosk") === "1") document.body.classList.add("kiosk");
document.documentElement.lang = CITY.lang || "en";

// What the screen says, unless the city says it otherwise.
const T = {
  loading: "Loading",
  noStation: "No station",
  addStation: "Add a station",
  noTrains: "No trains",
  unavailable: "Unavailable",
  delayed: "Data delayed",
  scheduled: "Scheduled",
  min: "min",
  walkMin: "min",
  hour: "hr",
  offline: "Connection lost, trying again",
  statusUnavailable: "Service information unavailable",
  goodService: "Good service on this station's lines",
  comingUp: "Coming up",
  stopsLoading: "Loading stops",
  stopsLeft: "This train has left the board",
  stopsNone: "The stops for this train aren't known",
  stopsFailed: "Couldn't load the stops",
  more: "Tap for more stops",
  close: "Tap to close",
  weather: {
    clear: "Clear", "part cloudy": "Part cloudy", cloudy: "Cloudy", fog: "Fog",
    drizzle: "Drizzle", rain: "Rain", snow: "Snow", storm: "Storms",
  },
  clock: (hour) => `${hour % 12 || 12}${hour < 12 ? "am" : "pm"}`,
  wifi: {
    title: "Wi-Fi set-up", join: "1. Join this Wi-Fi on your phone", password: "Password",
    open: "2. Then open in its browser", connecting: "Connecting to", connected: "Connected to",
    network: "the network", settings: "Settings page",
  },
  ...CITY.text,
};

const $ = (id) => document.getElementById(id);
let data = null;
let page = 0;
let lastInteraction = 0;
let offline = false;
let tickerText = null;

// ------------------------------------------------------- helpers, also for CITY

function el(tag, cls, ...children) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  node.append(...children.filter((c) => c != null && c !== ""));
  return node;
}

// Text that shrinks to fit its space (down to 65%), then ends in "…".
function fit(tag, cls, text) {
  return el(tag, `${cls} clip fit`, text);
}

function shrink(root) {
  for (const node of root.querySelectorAll(".fit")) {
    node.style.fontSize = "";
    const ratio = node.clientWidth / node.scrollWidth;
    if (ratio < 1) {
      const size = parseFloat(getComputedStyle(node).fontSize);
      node.style.fontSize = `${size * Math.max(0.65, ratio * 0.99)}px`;
    }
  }
}

function paint(node, line) {
  node.style.setProperty("--line", line.colour);
  node.style.setProperty("--on-line", line.text_colour);
  return node;
}

// Size of one design pixel (must match --p in the CSS).
function unitPx() {
  return Math.min(window.innerWidth / 480, window.innerHeight / 320);
}

const ICONS = {
  walk: "M8.3 2.4a1.5 1.5 0 1 0 .01 0ZM8.3 6.1 6.9 9.4 4.700 10.500M8.300 6.100l1.500 1.700 2.300.500M6.900 9.400l1.800 2v3.100M9.500 11.100l1.800 3.300",
  crowd: "M7.500 3.600a1.700 1.700 0 1 0 .01 0ZM2.800 5.800a1.300 1.300 0 1 0 .01 0ZM12.200 5.800a1.300 1.300 0 1 0 .01 0ZM3.700 13.500v-1.500a3.800 3.800 0 0 1 7.600 0v1.500Z",
  warning: "M8 1.800 1 14.200h14ZM8 6.500v3.500M8 12v.01",
  stop: "M5.200 1h5.600L15 5.200v5.600L10.800 15H5.200L1 10.800V5.200ZM8 4.600v4.200M8 11.400v.01",
};

function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("class", `icon icon-${name}`);
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", ICONS[name]);
  svg.append(path);
  return svg;
}

function when(train) {
  return train.word || `${train.minutes} ${T.min}`;
}

// Where the train is, or why that isn't shown.
function whereabouts(train) {
  if (data.arrivals.stale) return T.delayed;
  return train.location || (train.live ? "" : T.scheduled);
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

// Rebuild a part of the page only when what it shows has changed: the Pi's
// screen is slow to redraw.
const shown = new Map();
function update(id, key, build) {
  const text = JSON.stringify(key) + unitPx();
  if (shown.get(id) === text) return false;
  shown.set(id, text);
  const node = $(id);
  node.replaceChildren(...[build()].flat().filter(Boolean));
  shrink(node);
  return true;
}

// Everything a card or row shows, leaving out what changes every second.
const visible = ({ seconds, ...rest }) => [rest, data.arrivals.stale];

function render(animate = false) {
  if (!data) return;
  const { station, line } = data.selection;
  const arrivals = data.arrivals?.arrivals || [];
  if (page >= arrivals.length) page = 0;
  const arrival = arrivals[page];

  // The lines first: the station's name is fitted into the space they leave.
  update("filter", [station?.lines, line?.id], () => (station ? CITY.lines(station, line) : []));
  update("station", [station?.name, station?.name_local, station?.lines, line], () =>
    CITY.station(station || { name: T.noStation, lines: [] }, line));
  update("columns", CITY.columns || [], () => (CITY.columns || []).map((c) => el("span", null, c)));

  const card = $("next");
  card.classList.toggle("empty", !arrival);
  if (arrival) {
    paint(card, arrival);
    update("next", visible(arrival), () => CITY.card(arrival));
  } else {
    const title = !station && !data.arrivals_error ? T.addStation : data.arrivals_error ? T.unavailable : T.noTrains;
    const detail = data.arrivals_error || (line ? line.name : "");
    update("next", [title, detail], () => el("div", "message", el("p", "empty-title", title), el("p", null, detail)));
  }

  const others = arrivals.map((a, index) => [a, index]).filter(([, index]) => index !== page).slice(0, CITY.rows);
  update("list", others.map(([a, index]) => [visible(a), index]), () =>
    others.map(([a, index]) => {
      const row = paint(el("li", null, ...CITY.row(a)), a);
      row.dataset.index = index;
      row.onclick = () => { page = index; lastInteraction = Date.now(); render(true); };
      return row;
    }));

  if (animate) {
    card.classList.remove("flip");
    void card.offsetWidth; // restart the animation
    card.classList.add("flip");
  }
  renderStrip();
  renderTicker();
  renderWifi();
}

function walkTime(minutes) {
  if (minutes < 60) return `${Math.max(1, minutes)} ${T.walkMin}`;
  return `${Math.floor(minutes / 60)} ${T.hour} ${minutes % 60 || ""}`.trim();
}

function renderStrip() {
  const info = data.info || {};
  update("strip", info, () => {
    const items = [];
    if (info.walk_minutes != null) items.push(el("span", null, icon("walk"), walkTime(info.walk_minutes)));
    if (info.crowding) items.push(el("span", null, icon("crowd"), info.crowding));
    if (info.weather) {
      const { temperature, now, next, next_hour } = info.weather;
      const sky = next ? `${T.weather[next]} ${T.clock(next_hour)}` : T.weather[now] || "";
      items.push(el("span", null, `${temperature}° ${sky}`));
    }
    return items;
  });
}

// ["now" (something is wrong) | "calm", text]
function tickerMessage() {
  if (offline) return ["now", T.offline];
  if (!data?.status) return ["calm", T.statusUnavailable];
  const now = data.status.notices.map((n) => n.text);
  const planned = (data.info?.planned || []).map((n) => `${T.comingUp}: ${n.text}`);
  return [now.length ? "now" : "calm", [...(now.length ? now : [T.goodService]), ...planned].join("   ·   ")];
}

// The ticker is rebuilt only when its text changes; otherwise the running
// animation is left alone.
function renderTicker() {
  const [state, text] = tickerMessage();
  if (state + text === tickerText) return;
  tickerText = state + text;
  $("ticker").classList.toggle("calm", state === "calm");
  $("ticker-lead").replaceChildren(...(CITY.tickerLead ? CITY.tickerLead(state) : []));
  const track = $("ticker-track");
  track.style.animation = "none";
  track.replaceChildren(el("span", null, text), el("span", null, text));
  void track.offsetWidth;
  const [first, second] = track.children;
  if (first.offsetWidth <= track.parentNode.clientWidth) return second.remove(); // it all fits: stay still
  const distance = second.offsetLeft - first.offsetLeft + parseFloat(getComputedStyle(second).paddingLeft);
  track.style.setProperty("--shift", `-${distance}px`);
  // Move in whole steps of about 2 screen pixels, like the columns of an LED
  // sign: it looks right, and the browser draws far fewer frames. The start is
  // held for a moment, so the beginning can be read.
  const steps = Math.max(1, Math.round(distance / (2 * unitPx())));
  track.style.animation = `scroll ${distance / (unitPx() * TICKER_SPEED)}s steps(${steps}) 2s infinite`;
}

// ----------------------------------------------------------------- overlay

let stops = null; // {train, page} while a train's next stops are showing

function closeOverlay() {
  stops = null;
  $("overlay").hidden = true;
}

async function openStops(arrival) {
  const mine = { arrival, train: null, error: "", page: 0 };
  stops = mine;
  lastInteraction = Date.now();
  renderStops();
  try {
    const r = await fetch(`/api/trains/${encodeURIComponent(arrival.id)}/stops`);
    if (r.status === 404) throw new Error(T.stopsLeft);
    if (!r.ok) throw new Error(T.stopsFailed);
    mine.train = await r.json();
    if (!mine.train.stops.length) mine.error = T.stopsNone;
  } catch (error) {
    mine.error = error instanceof TypeError ? T.stopsFailed : error.message;
  }
  if (stops === mine) renderStops();
}

function renderStops() {
  const { arrival, train, error, page: at } = stops;
  const overlay = $("overlay");
  paint(overlay, arrival);
  const header = el("header");
  header.append(el("b", "clip", arrival.destination), el("span", null, when(arrival)));
  const all = train?.stops || [];
  let body;
  if (error || !train) {
    body = el("div", "message");
    body.append(el("p", null, error || T.stopsLoading));
  } else {
    body = el("ol", "stops");
    for (const stop of all.slice(at * STOPS_PER_PAGE, (at + 1) * STOPS_PER_PAGE)) {
      const row = el("li");
      row.append(el("time", null, stop.time), el("span", "clip", stop.name), el("em", null, `${stop.minutes} ${T.min}`));
      body.append(row);
    }
  }
  const pages = Math.ceil(all.length / STOPS_PER_PAGE);
  const footer = el("footer");
  footer.append(el("span", null, at + 1 < pages ? T.more : T.close));
  if (pages > 1) footer.append(el("span", null, `${at + 1}/${pages}`));
  overlay.replaceChildren(header, body, footer);
  overlay.hidden = false;
}

$("overlay").onclick = () => {
  if (!stops) return; // Wi-Fi set-up stays until it is done
  lastInteraction = Date.now();
  if ((stops.page + 1) * STOPS_PER_PAGE < (stops.train?.stops.length || 0)) {
    stops.page += 1;
    renderStops();
  } else {
    closeOverlay();
  }
};

let wifiShown = "";

function renderWifi() {
  const wifi = data.wifi;
  const key = wifi ? JSON.stringify(wifi) : "";
  if (key === wifiShown) return;
  wifiShown = key;
  if (!wifi) return closeOverlay();
  stops = null;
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
      line(T.wifi.join, wifi.hotspot_ssid),
      line(T.wifi.password, wifi.hotspot_password),
      line(T.wifi.open, wifi.setup_url.replace("http://", "")));
  } else if (wifi.mode === "connecting") {
    body.append(line(T.wifi.connecting, wifi.ssid));
  } else if (!wifi.error) {
    body.append(line(T.wifi.connected, wifi.ssid || T.wifi.network));
    if (wifi.setup_url) body.append(line(T.wifi.settings, wifi.setup_url.replace("http://", "")));
  }
  const header = el("header");
  header.append(el("b", null, T.wifi.title));
  const overlay = $("overlay");
  paint(overlay, { colour: "var(--accent)", text_colour: "#000" });
  overlay.replaceChildren(header, body);
  overlay.hidden = false;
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
    const r = await fetch(`/api/display?limit=${FETCH}`, { cache: "no-store" });
    if (!r.ok) throw new Error(r.status);
    data = await r.json();
    offline = false;
  } catch {
    offline = true;
  }
  loading = false;
  if (Date.now() - lastInteraction > IDLE_RESET_MS) {
    page = 0;
    if (stops) closeOverlay();
  }
  if (data) render();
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
    if (event.type === "selection") { page = 0; if (stops) closeOverlay(); load(); }
  };
}

// -------------------------------------------------------------------- input

$("station").onclick = () => press("station-next");
$("filter").onclick = () => press("line-next");
$("next").onclick = () => step(1);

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
  if (hold && Math.hypot(e.clientX - hold.x, e.clientY - hold.y) > unitPx() * 29) cancelHold();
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
  };
  if (map[e.key]) { e.preventDefault(); map[e.key](); }
});

window.addEventListener("resize", () => { tickerText = null; render(); });

// Text is measured to fit it in, so have the fonts first.
Promise.all([...document.fonts].map((f) => f.load().catch(() => {}))).then(() => { load(); listen(); });

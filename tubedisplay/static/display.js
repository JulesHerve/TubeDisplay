// TubeDisplay front end for the OSOYOO 3.5" 480×320 screen. Polls /api/display,
// listens to /api/events for button presses, and shows the next train, the
// trains after it, and a ticker of line disruptions.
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
    const location = cleanLocation(arrival.current_location) || arrival.platform || "";
    $("loc").textContent = data.arrivals.stale ? "DATA DELAYED" : location;
  } else {
    $("tag").textContent = selection.line ? `${selection.line.name} only` : "NO TRAINS";
    dest.textContent = data.arrivals_error ? "UNAVAILABLE" : "NO DEPARTURES";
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
    row.append(el("span", "time", when(a)), el("span", "row-dest", a.destination));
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
  renderTicker();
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
  if (Date.now() - lastInteraction > IDLE_RESET_MS) page = 0;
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
    if (event.type === "selection") { page = 0; load(); }
  };
}

// -------------------------------------------------------------------- input

$("station").onclick = () => press("station-next");
$("filter").onclick = () => press("line-next");
$("next").onclick = () => step(1);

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

window.addEventListener("resize", () => { tickerText = ""; render(); });

document.fonts.ready.then(() => { load(); listen(); });

// Sydney: dot-matrix platform indicators, with the platform number up front.
"use strict";

const CITY = {
  lang: "en-AU",
  rows: 3, // under the next train
  text: {
    goodService: "Good service on this station's lines",
    weather: {
      clear: "Fine", "part cloudy": "Partly cloudy", cloudy: "Cloudy", fog: "Fog",
      drizzle: "Drizzle", rain: "Showers", snow: "Snow", storm: "Storms",
    },
  },

  station: (station) => fit("div", "name", station.name),
  // The chosen line shows only when there is one. Tapping that corner still
  // changes it.
  lines: (station, chosen) => (chosen ? paint(el("div", "badge", chosen.short), chosen) : []),
  card: (train) => [
    train.platform
      ? el("div", "side", el("div", "label", "Platform"), el("div", "number", train.platform))
      : null,
    el("div", "info",
      fit("div", "line", train.line_name),
      fit("div", "dest", train.destination),
      el("div", "note clip", train.note),
      el("div", "loc clip", whereabouts(train))),
    train.word
      ? el("div", "min word", train.word)
      : el("div", "min", el("b", null, String(train.minutes)), el("small", null, T.min)),
  ],
  row: (train) => [
    el("div", "badge", train.short),
    el("div", "plat", train.platform ? `Plat ${train.platform}` : ""),
    el("div", "to", fit("div", "dest", train.destination), el("div", "note clip", train.note)),
    el("div", "min", when(train)),
  ],
};

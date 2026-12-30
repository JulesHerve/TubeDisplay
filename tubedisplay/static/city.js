// Singapore: like the MRT's signs, with station codes and Chinese names.
"use strict";

const CITY = {
  lang: "en-SG",
  rows: 3, // under the next train
  text: {
    goodService: "Train services are running normally",
    weather: {
      clear: "Fair", "part cloudy": "Partly cloudy", cloudy: "Cloudy", fog: "Hazy",
      drizzle: "Light rain", rain: "Showers", snow: "Snow", storm: "Thundery showers",
    },
  },

  // The codes come first, as on the signs. With a line chosen, the others fade.
  station: (station, chosen) => [
    ...station.lines.map((line) =>
      paint(el("span", !chosen || chosen.id === line.id ? "code" : "code off", line.code || line.short), line)),
    fit("div", "name", station.name),
    station.name_local ? el("div", "local", station.name_local) : null,
  ],
  lines: () => [],
  card: (train) => [
    el("div", "tag", "Towards"),
    el("div", "main", fit("div", "dest", train.destination), minutes(train)),
    el("div", "foot",
      el("div", "loc clip", whereabouts(train)),
      train.platform ? el("div", "platform", `Platform ${train.platform}`) : null),
  ],
  row: (train) => [
    el("div", "badge", train.short),
    fit("div", "dest", `Towards ${train.destination}`),
    minutes(train),
  ],

  tickerLead: (state) => (state === "now" ? [icon("stop")] : []),
};

function minutes(train) {
  return train.word
    ? el("div", "min word", train.word)
    : el("div", "min", el("b", null, String(train.minutes)), el("small", null, T.min));
}

// Boston: the T's signs, with the next train on a band of its line's colour.
"use strict";

const CITY = {
  lang: "en-US",
  rows: 3, // under the next train
  text: { goodService: "No delays reported on this station's lines" },

  station: (station) => fit("div", "name", station.name),
  // One dot per line: the Green Line's branches share theirs.
  lines(station, chosen) {
    const names = [...new Set(station.lines.map(family))];
    return names.map((name) => {
      const line = station.lines.find((l) => family(l) === name);
      const on = !chosen || family(chosen) === name;
      const label = chosen && on ? chosen.name : name;
      return paint(el("span", on ? "legend" : "legend off", el("i"), names.length > 3 ? "" : label), line);
    });
  },
  card: (train) => [
    el("div", "tag clip", [train.line_name, train.direction].filter(Boolean).join(" · ")),
    el("div", "main", fit("div", "dest", train.destination), minutes(train)),
    el("div", "loc clip", whereabouts(train)),
  ],
  row: (train) => [el("div", "badge", train.short), fit("div", "dest", train.destination), minutes(train)],

  tickerLead: (state) => (state === "now" ? [icon("warning")] : []),
};

const family = (line) => line.name.replace(/ Line .$/, " Line");

function minutes(train) {
  return train.word
    ? el("div", "min word", train.word)
    : el("div", "min", el("b", null, String(train.minutes)), el("small", null, T.min));
}

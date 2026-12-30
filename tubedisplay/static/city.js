// Washington: Metro's platform signs, a table of LN, CAR, DEST and MIN.
"use strict";

const CITY = {
  lang: "en-US",
  rows: 4, // under the next train
  columns: ["LN", "CAR", "DEST", "MIN"],
  text: { goodService: "Metrorail is running normally on these lines" },

  station: (station) => fit("div", "name", station.name),
  // The signs have no room for a line picker: the chosen line shows only when
  // there is one. Tapping that corner still changes it.
  lines: (station, chosen) => (chosen ? paint(el("div", "badge", chosen.short), chosen) : []),
  card: (train) => cells(train),
  row: (train) => cells(train),
};

function cells(train) {
  return [
    el("div", "badge", train.short),
    el("div", "cars", train.cars || "-"),
    fit("div", "dest", train.destination),
    el("div", "min", train.word || String(train.minutes)),
  ];
}

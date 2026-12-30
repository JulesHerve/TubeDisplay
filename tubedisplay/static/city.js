// Paris: the Métro's station screens, in French.
"use strict";

const CITY = {
  lang: "fr",
  rows: 3, // under the next train
  text: {
    loading: "Chargement",
    noStation: "Aucune station",
    addStation: "Ajoutez une station",
    noTrains: "Aucun train annoncé",
    unavailable: "Indisponible",
    delayed: "Données retardées",
    scheduled: "Horaire théorique",
    min: "mn",
    hour: "h",
    offline: "Connexion perdue, nouvel essai en cours",
    statusUnavailable: "Info trafic indisponible",
    goodService: "Trafic normal sur les lignes de cette station",
    comingUp: "À venir",
    stopsLoading: "Chargement des arrêts",
    stopsLeft: "Ce train n'est plus affiché",
    stopsNone: "Arrêts inconnus pour ce train",
    stopsFailed: "Impossible de charger les arrêts",
    more: "Touchez pour la suite",
    close: "Touchez pour fermer",
    weather: {
      clear: "Clair", "part cloudy": "Éclaircies", cloudy: "Nuageux", fog: "Brouillard",
      drizzle: "Bruine", rain: "Pluie", snow: "Neige", storm: "Orage",
    },
    clock: (hour) => `${hour}h`,
    wifi: {
      title: "Réglage du Wi-Fi", join: "1. Rejoignez ce Wi-Fi sur votre téléphone", password: "Mot de passe",
      open: "2. Puis ouvrez dans son navigateur", connecting: "Connexion à", connected: "Connecté à",
      network: "ce réseau", settings: "Page de réglages",
    },
  },

  station: (station) => fit("div", "name", station.name),
  lines: (station, chosen) =>
    station.lines.map((line) =>
      paint(el("span", !chosen || chosen.id === line.id ? "badge" : "badge off", line.short), line)),
  card: (train) => [
    el("div", "badge", train.short),
    el("div", "info",
      el("div", "tag clip", "Prochain train"),
      fit("div", "dest", train.destination),
      el("div", "loc clip", whereabouts(train))),
    el("div", "when", minutes(train), train.platform ? el("div", "platform", `Voie ${train.platform}`) : null),
  ],
  row: (train) => [el("div", "badge", train.short), fit("div", "dest", train.destination), minutes(train)],

  tickerLead: () => [el("b", "info-trafic", "Info trafic")],
};

function minutes(train) {
  return el("div", "min", el("b", null, train.word || String(train.minutes)), el("small", null, T.min));
}

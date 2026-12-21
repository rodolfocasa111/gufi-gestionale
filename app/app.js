"use strict";

const schermo = document.getElementById("schermo");
const pannello = document.getElementById("pannello");
let dati = null;
let scheda = "turni";
let eventoInstalla = null;

// --- MEMORIA DEL TELEFONO (solo il codice di accesso) ---
const memoria = {
  leggi() { try { return localStorage.getItem("gufi_token"); } catch { return this.temp ?? null; } },
  scrivi(v) { this.temp = v; try { v ? localStorage.setItem("gufi_token", v) : localStorage.removeItem("gufi_token"); } catch { /* navigazione privata */ } },
};

// --- COSTRUZIONE PAGINA: i testi dal server passano sempre da textContent ---
function el(tag, attributi = {}, ...figli) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attributi)) {
    if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v === true) n.setAttribute(k, "");
    else if (v !== false && v != null) n.setAttribute(k, v);
  }
  n.append(...figli.flat().filter((f) => f != null && f !== false));
  return n;
}

function avvisa(testo) {
  const a = document.getElementById("avviso");
  a.textContent = testo;
  a.classList.add("visibile");
  clearTimeout(avvisa.t);
  avvisa.t = setTimeout(() => a.classList.remove("visibile"), 4000);
}

class ErroreApp extends Error {}
const SENZA_RETE = "Connessione assente o troppo lenta. Controlla la rete e riprova.";

async function chiama(azione, corpo, attesa = 20000) {
  const intestazioni = {};
  const token = memoria.leggi();
  if (token && azione !== "accedi") intestazioni.Authorization = `Bearer ${token}`;
  if (corpo && !(corpo instanceof FormData)) {
    intestazioni["Content-Type"] = "application/json";
    corpo = JSON.stringify(corpo);
  }
  if (window.NATIVO && !(corpo instanceof FormData)) {
    let n;
    try { n = await NATIVO.invia(`${SERVER}/${azione}`, intestazioni, corpo && JSON.parse(corpo), attesa); } catch { throw new ErroreApp(SENZA_RETE); }
    return esito(azione, n, n.dati);
  }
  const stop = new AbortController();
  const t = setTimeout(() => stop.abort(), attesa);
  let r, j;
  try {
    r = await fetch(`${SERVER}/${azione}`, { method: "POST", headers: intestazioni, body: corpo, signal: stop.signal });
    j = await r.json();
  } catch {
    throw new ErroreApp(SENZA_RETE);
  } finally {
    clearTimeout(t);
  }
  return esito(azione, r, j);
}

function esito(azione, r, j) {
  if (r.ok) return j;
  if (r.status === 401 && azione !== "accedi") {
    memoria.scrivi(null);
    dati = null;
    sorveglianza.ferma();
    if (pannello.open) pannello.close();
    mostraAccesso("Accesso scaduto o password cambiata. Accedi di nuovo.");
  }
  throw new ErroreApp(j?.errore || "Qualcosa non ha funzionato. Riprova.");
}

// --- DATE ---
const giornoDa = (iso) => new Date(`${iso}T12:00:00`);
function nomeGiorno(iso) {
  const diff = Math.round((giornoDa(iso) - giornoDa(dati.oggi)) / 86400000);
  const esteso = giornoDa(iso).toLocaleDateString("it-IT", { weekday: "long", day: "numeric", month: "long" });
  const prefisso = { "-1": "Ieri, ", 0: "Oggi, ", 1: "Domani, " }[diff] ?? "";
  return prefisso ? prefisso + esteso : esteso[0].toUpperCase() + esteso.slice(1);
}
const soloOra = (s) => (s ? s.split(/\s+/)[1]?.slice(0, 5) ?? s : null);

// --- ACCESSO ---
function mostraAccesso(messaggio) {
  const errore = el("p", { class: "errore", role: "alert" }, messaggio ?? "");
  const invia = el("button", { class: "primario" }, "Entra");
  const cognome = el("input", { type: "text", id: "cognome", autocomplete: "username", autocapitalize: "words", spellcheck: "false", required: true });
  const password = el("input", { type: "password", id: "password", autocomplete: "current-password", required: true });
  const modulo = el("form", {
    onsubmit: async (e) => {
      e.preventDefault();
      errore.textContent = "";
      invia.disabled = true;
      invia.textContent = "Accesso in corso…";
      try {
        const r = await chiama("accedi", { cognome: cognome.value, password: password.value });
        memoria.scrivi(r.token);
        scheda = "turni";
        await aggiorna();
      } catch (x) {
        errore.textContent = x.message;
        invia.disabled = false;
        invia.textContent = "Entra";
      }
    },
  }, el("label", { for: "cognome" }, "Cognome"), cognome, el("label", { for: "password" }, "Password"), password, errore, invia);
  schermo.replaceChildren(el("div", { class: "accesso" },
    el("img", { src: "icone/logo.png", alt: "I Gufi della Notte Security", width: "392", height: "392" }),
    el("p", { class: "tenue" }, "Accesso operatori"),
    modulo, riquadroInstalla()));
}

// --- INSTALLAZIONE ---
function riquadroInstalla() {
  if (window.NATIVO || matchMedia("(display-mode: standalone)").matches || navigator.standalone) return null;
  const iphone = /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  if (iphone) {
    return el("div", { class: "installa" }, el("p", {}, el("b", {}, "Metti l'app sul telefono")),
      el("p", { class: "tenue piccolo" }, "Apri questa pagina con Safari, tocca il pulsante Condividi e scegli «Aggiungi alla schermata Home»."));
  }
  if (!eventoInstalla) return null;
  return el("div", { class: "installa" }, el("p", {}, el("b", {}, "Metti l'app sul telefono")),
    el("button", { type: "button", onclick: async () => { const e = eventoInstalla; eventoInstalla = null; await e.prompt(); disegna(); } }, "Installa l'app"));
}
addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault();
  eventoInstalla = e;
  const vecchio = document.querySelector(".installa");
  const contenitore = document.querySelector(".accesso") ?? document.querySelector(".contenuto");
  if (!vecchio && contenitore) contenitore.append(riquadroInstalla() ?? "");
});

// --- TURNI ---
async function aggiorna() {
  dati = await chiama("turni");
  sorveglianza.imposta(dati.controllo);
  disegna();
}

async function ricarica(e) {
  const b = e?.currentTarget;
  if (b) b.disabled = true;
  try { await aggiorna(); } catch (x) { if (memoria.leggi()) mostraProblema(x.message); }
}

function mostraProblema(messaggio) {
  schermo.replaceChildren(el("div", { class: "vuoto" }, el("h3", {}, "Non riesco a caricare i turni"), el("p", { class: "tenue" }, messaggio),
    el("button", { class: "primario", style: "margin-top:20px", onclick: ricarica }, "Riprova")));
}

function schedaTurno(t, evidenza) {
  const domani = giornoDa(t.giorno) - giornoDa(dati.oggi) > 0;
  const mappa = `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(t.indirizzo || t.postazione)}`;
  const azioni = el("div", { class: "azioni" });
  if (!domani || evidenza) {
    if (!t.entrata) azioni.append(el("button", { class: evidenza ? "primario" : "", onclick: () => apriTimbra(t, "IN") }, "Registra entrata"));
    else if (!t.uscita) azioni.append(el("button", { class: "primario", onclick: () => apriTimbra(t, "OUT") }, "Registra uscita"));
  }
  azioni.append(el("a", { class: "bottone", href: mappa, target: "_blank", rel: "noopener" }, "Apri il navigatore"));
  if (t.entrata || t.uscita) azioni.append(el("button", { onclick: () => apriTimbra(t, "EXTRA") }, "Aggiungi una foto"));
  if (!t.entrata && !t.uscita && !domani) azioni.append(el("button", { class: "testo", onclick: () => apriTimbra(t, "OUT") }, "Hai dimenticato l'entrata? Registra solo l'uscita"));
  return el("article", { class: `turno${evidenza ? " ora" : ""}` },
    el("p", { class: "orario" }, `${t.inizio || "--:--"} – ${t.fine || "--:--"}`),
    el("h3", {}, t.postazione),
    t.indirizzo ? el("p", { class: "tenue" }, t.indirizzo) : null,
    t.entrata || t.uscita ? el("div", { class: "stato" },
      el("p", {}, "Entrata", el("b", { class: t.entrata ? "fatto" : "tenue" }, soloOra(t.entrata) ?? "Non registrata")),
      el("p", {}, "Uscita", el("b", { class: t.uscita ? "fatto" : "tenue" }, soloOra(t.uscita) ?? "Da registrare"))) : null,
    dati.controllo.attivo && dati.controllo.id_turno === t.id ? sorveglianza.riquadro() : null,
    azioni);
}

function riquadroVerifica() {
  const v = dati.controllo.verifica;
  const t = v && dati.attivi.find((x) => x.id === dati.controllo.id_turno);
  if (!t) return null;
  return el("section", { class: "verifica", role: "alert" }, el("h3", {}, "Verifica di presenza"),
    el("p", {}, `Scatta una foto dalla postazione entro ${v.minuti} ${v.minuti === 1 ? "minuto" : "minuti"}.`),
    el("button", { class: "primario", onclick: () => apriTimbra(t, "VERIFICA") }, "Fai la verifica"));
}

function mostraInformativa() {
  const c = dati.controllo;
  const errore = el("p", { class: "errore", role: "alert" });
  schermo.replaceChildren(el("div", { class: "informativa" },
    el("h1", {}, "Posizione durante il turno"),
    el("p", {}, "Prima di continuare leggi come viene usata la tua posizione."),
    el("ul", {},
      el("li", {}, window.NATIVO
        ? "Viene registrata solo da quando segni l'entrata a quando segni l'uscita, anche con l'app in secondo piano o lo schermo spento."
        : "Viene registrata solo da quando segni l'entrata a quando segni l'uscita."),
      el("li", {}, "I responsabili vedono dove sei, gli spostamenti e la distanza dalla postazione."),
      el("li", {}, `Ogni ${c.ogni} minuti di turno ti viene chiesta una foto di verifica.`),
      el("li", {}, `Le posizioni vengono eliminate dopo ${c.giorni} ${c.giorni === 1 ? "giorno" : "giorni"}. Foto e orari restano nel gestionale.`),
      el("li", {}, "Nella scheda del turno vedi sempre se la posizione è condivisa.")),
    el("p", { class: "tenue" }, "Per domande, o per vedere i dati che ti riguardano, rivolgiti ai responsabili."),
    errore,
    el("button", { class: "primario", onclick: async (e) => {
      const b = e.currentTarget;
      b.disabled = true;
      try { await chiama("informativa"); await aggiorna(); } catch (x) { errore.textContent = x.message; b.disabled = false; }
    } }, "Ho letto"),
    el("button", { class: "testo", onclick: esci }, "Esci dall'app")));
}

function vistaTurni() {
  if (!dati.attivi.length) {
    return [el("div", { class: "vuoto" }, el("h3", {}, "Nessun turno in programma"), el("p", { class: "tenue" }, "Quando il responsabile ti assegna un turno lo trovi qui."))];
  }
  // In evidenza: il turno in corso, altrimenti il primo di oggi, altrimenti il prossimo.
  const a = dati.attivi;
  const primo = a.find((t) => t.entrata && !t.uscita) ?? a.find((t) => t.giorno === dati.oggi) ?? a.find((t) => t.giorno > dati.oggi) ?? a[0];
  const pezzi = [];
  let giorno = null;
  for (const t of [primo, ...a.filter((x) => x !== primo)]) {
    if (t.giorno !== giorno || pezzi.length === 2) pezzi.push(el("h2", {}, nomeGiorno(t.giorno)));
    giorno = t.giorno;
    pezzi.push(schedaTurno(t, t === primo));
  }
  return pezzi;
}

function vistaStorico() {
  if (!dati.storico.length) return [el("div", { class: "vuoto" }, el("h3", {}, "Ancora nessun turno passato"))];
  return [el("h2", {}, "Ultimi turni"), ...dati.storico.map((t) => el("div", { class: "riga" },
    el("div", {}, el("b", {}, t.postazione), el("p", { class: "tenue piccolo" }, nomeGiorno(t.giorno))),
    el("div", {}, `${soloOra(t.entrata) ?? "--:--"} – ${soloOra(t.uscita) ?? "--:--"}`,
      el("p", { class: "tenue piccolo" }, `previsto ${t.inizio || "--"} – ${t.fine || "--"}`))))];
}

function disegna() {
  if (!dati) return mostraAccesso();
  if (dati.controllo.attivo && !dati.controllo.informativa) return mostraInformativa();
  const voce = (id, nome) => el("button", { "aria-current": scheda === id ? "page" : null, onclick: () => { scheda = id; disegna(); scrollTo(0, 0); } }, nome);
  schermo.replaceChildren(
    el("header", { class: "testata" }, el("img", { src: "icone/logo.png", alt: "" }),
      el("div", {}, el("h1", {}, scheda === "turni" ? "I tuoi turni" : "Storico"), el("p", { class: "tenue" }, dati.operatore.nome)),
      el("button", { onclick: ricarica }, "Aggiorna")),
    riquadroVerifica() ?? "",
    el("div", { class: "contenuto" }, scheda === "turni" ? vistaTurni() : vistaStorico(), riquadroInstalla()),
    el("button", { class: "testo", onclick: esci }, "Esci dall'app"),
    el("nav", { "aria-label": "Sezioni" }, voce("turni", "Turni"), voce("storico", "Storico")));
}

async function esci() {
  if (!confirm("Vuoi uscire? Per rientrare serve la password.")) return;
  await sorveglianza.invia();
  try { await chiama("esci"); } catch { /* si esce comunque dal telefono */ }
  sorveglianza.ferma();
  memoria.scrivi(null);
  dati = null;
  mostraAccesso();
}

// --- FOTO E POSIZIONE ---
async function comprimi(file) {
  const url = URL.createObjectURL(file);
  try {
    const img = new Image();
    img.src = url;
    await img.decode();
    const scala = Math.min(1, 1600 / Math.max(img.naturalWidth, img.naturalHeight));
    const c = document.createElement("canvas");
    c.width = Math.round(img.naturalWidth * scala);
    c.height = Math.round(img.naturalHeight * scala);
    c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
    const b = await new Promise((ok) => c.toBlob(ok, "image/jpeg", 0.72));
    if (!b) throw new Error();
    return b;
  } catch {
    throw new ErroreApp("Non riesco a leggere questa foto. Scattane un'altra.");
  } finally {
    URL.revokeObjectURL(url);
  }
}

function leggiPosizione() {
  if (window.NATIVO) return NATIVO.posizione().then((p) => ({ ...p, precisione: Math.round(p.precisione), presa: Date.now() }));
  return new Promise((ok) => {
    if (!navigator.geolocation) return ok({ errore: "Questo telefono non fornisce la posizione." });
    navigator.geolocation.getCurrentPosition(
      (p) => ok({ lat: p.coords.latitude, lon: p.coords.longitude, precisione: Math.round(p.coords.accuracy), presa: Date.now() }),
      (e) => ok({ errore: e.code === 1 ? "Posizione non consentita. Attivala nelle impostazioni del telefono per questa app." : "Posizione non trovata. Prova all'aperto o attiva il GPS." }),
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 });
  });
}

const TESTI = {
  IN: { titolo: "Registra entrata", fatto: "Entrata registrata" },
  OUT: { titolo: "Registra uscita", fatto: "Uscita registrata" },
  VERIFICA: { titolo: "Invia la verifica", fatto: "Verifica inviata" },
  EXTRA: { titolo: "Aggiungi una foto", fatto: "Foto inviata" },
};

function apriTimbra(t, tipo) {
  let foto = null, posizione = null, invio = false, lettura = 0;
  const errore = el("p", { class: "errore", role: "alert" });
  const anteprima = el("div");
  const riquadroGps = el("div");
  const scelta = el("input", { type: "file", accept: "image/*", capture: tipo === "EXTRA" ? null : "environment", hidden: true });
  const scatta = el("button", { type: "button", onclick: () => scelta.click() }, "Scatta la foto");
  const conferma = el("button", { type: "button", class: "primario" }, TESTI[tipo].titolo);
  const nota = tipo === "EXTRA" ? el("input", { type: "text", id: "nota", maxlength: "40", placeholder: "Es. cancello aperto" }) : null;

  scelta.addEventListener("change", async () => {
    if (!scelta.files[0]) return;
    errore.textContent = "";
    scatta.disabled = true;
    try {
      foto = await comprimi(scelta.files[0]);
      const url = URL.createObjectURL(foto);
      anteprima.replaceChildren(el("img", { class: "anteprima", src: url, alt: "Foto scattata", onload: () => URL.revokeObjectURL(url) }));
      scatta.textContent = "Rifai la foto";
    } catch (x) { errore.textContent = x.message; }
    scatta.disabled = false;
    scelta.value = "";
    aggiornaConferma();
  });

  function aggiornaConferma() {
    conferma.disabled = invio || !posizione || ((tipo === "EXTRA" || tipo === "VERIFICA") && !foto);
  }
  async function cercaPosizione() {
    const n = ++lettura;
    posizione = null;
    riquadroGps.replaceChildren(el("div", { class: "posizione" }, "Cerco la tua posizione…"));
    aggiornaConferma();
    const p = await leggiPosizione();
    if (n !== lettura) return;
    posizione = p;
    riquadroGps.replaceChildren(p.errore
      ? el("div", { class: "posizione no" }, el("p", {}, p.errore), el("p", { class: "tenue piccolo" }, "Puoi continuare, ma risulterà «Non rilevata»."),
        el("button", { type: "button", class: "testo", onclick: cercaPosizione }, "Cerca di nuovo"))
      : el("div", { class: "posizione ok" }, `Posizione trovata, precisa entro ${p.precisione} metri`));
    aggiornaConferma();
  }

  conferma.addEventListener("click", async () => {
    // Pannello rimasto aperto: la posizione va riletta, non si usa quella vecchia.
    if (posizione?.presa && Date.now() - posizione.presa > 120000) {
      errore.textContent = "Aggiorno la posizione: tra un attimo premi di nuovo.";
      return cercaPosizione();
    }
    invio = true;
    aggiornaConferma();
    conferma.textContent = "Invio in corso…";
    errore.textContent = "";
    const f = new FormData();
    f.set("id_turno", t.id);
    if (tipo === "IN" || tipo === "OUT") f.set("tipo", tipo);
    if (nota) f.set("nota", nota.value);
    if (posizione.lat != null) { f.set("lat", posizione.lat); f.set("lon", posizione.lon); f.set("simulata", posizione.simulata ? "1" : ""); }
    if (foto) f.set("foto", foto, "foto.jpg");
    try {
      if (tipo === "OUT") await sorveglianza.invia(); // gli ultimi spostamenti prima di chiudere il turno
      await chiama({ EXTRA: "foto", VERIFICA: "verifica" }[tipo] ?? "timbra", f, 60000);
      pannello.close();
      avvisa(TESTI[tipo].fatto);
      await ricarica();
    } catch (x) {
      errore.textContent = x.message;
      invio = false;
      conferma.textContent = TESTI[tipo].titolo;
      aggiornaConferma();
    }
  });

  pannello.replaceChildren(
    el("h1", {}, TESTI[tipo].titolo),
    el("p", { class: "tenue" }, `${t.postazione}, ${nomeGiorno(t.giorno).toLowerCase()}`),
    el("div", { class: "gruppo" }, anteprima, scelta, scatta, nota ? el("div", {}, el("label", { for: "nota", style: "margin-top:4px" }, "Nota (facoltativa)"), nota) : null, riquadroGps, errore, conferma,
      el("button", { type: "button", class: "testo", onclick: () => pannello.close() }, "Annulla")),
    el("p", { class: "tenue piccolo", style: "margin-top:12px" }, dati.controllo.attivo
      ? "Tra l'entrata e l'uscita la posizione è condivisa con i responsabili. Fuori dal turno non viene letta."
      : "La posizione viene letta solo adesso, mentre registri. L'app non ti segue durante il turno."));
  pannello.oncancel = (e) => { if (invio) e.preventDefault(); };
  pannello.showModal();
  cercaPosizione();
}

// --- AVVIO ---
if ("serviceWorker" in navigator && !window.NATIVO) navigator.serviceWorker.register("sw.js").catch(() => {});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && dati && !pannello.open) aggiorna().catch(() => {});
});
if (memoria.leggi()) {
  schermo.replaceChildren(el("p", { class: "vuoto tenue" }, "Carico i tuoi turni…"));
  ricarica();
} else {
  mostraAccesso();
}

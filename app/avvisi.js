// Pagina dei responsabili: collega questo telefono alle notifiche e mostra gli ultimi avvisi.
const SERVER_AVVISI = SERVER.replace(/app-operatori$/, "avvisi");
const schermo = document.getElementById("schermo");
const CHIAVE_TOKEN = "gufi-avvisi";
const codiceNelLink = new URLSearchParams(location.hash.slice(1)).get("codice") ?? "";
const iphone = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
const daHome = matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;

function el(tag, prop = {}, ...figli) {
  const e = Object.assign(document.createElement(tag), prop);
  e.append(...figli);
  return e;
}
async function chiama(azione, dati = {}) {
  let r, j;
  try {
    r = await fetch(SERVER_AVVISI, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ azione, ...dati }) });
    j = await r.json();
  } catch {
    throw new Error("Nessuna connessione. Riprova tra poco.");
  }
  if (!r.ok) throw Object.assign(new Error(j.errore ?? "Qualcosa non ha funzionato."), { stato: r.status });
  return j;
}
const daB64 = (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
const testata = () => el("header", { className: "testata" }, el("img", { src: "icone/logo.png", alt: "" }), el("div", {}, el("h1", { textContent: "Avvisi responsabili" })));

function istruzioniIphone() {
  const passi = el("ol", { className: "passi" });
  if (codiceNelLink) passi.append(el("li", {}, "Annota il codice: ", el("b", { textContent: codiceNelLink })));
  for (const t of ["In Safari premi il pulsante Condividi.", "Scegli «Aggiungi alla schermata Home».", "Apri «Avvisi Gufi» dalla schermata Home e scrivi il codice."]) passi.append(el("li", { textContent: t }));
  schermo.replaceChildren(testata(), el("h2", { textContent: "Prima di iniziare, su iPhone" }), passi);
}

function schermataCodice(messaggio = "") {
  const codice = el("input", { type: "text", id: "codice", value: codiceNelLink, autocomplete: "off", maxLength: 12, required: true });
  const tutto = el("input", { type: "checkbox", id: "tutto" });
  const errore = el("p", { className: "errore", textContent: messaggio });
  const bottone = el("button", { className: "primario", textContent: "Attiva le notifiche" });
  bottone.style.marginTop = "24px";
  const modulo = el("form", {},
    el("label", { htmlFor: "codice", textContent: "Codice creato dal gestionale" }), codice,
    el("label", { className: "scelta", htmlFor: "tutto" }, tutto, "Avvisami subito anche per timbrature e modifiche ai turni"),
    el("p", { className: "tenue piccolo", textContent: "Senza questa spunta arrivano subito solo le urgenze, più un riepilogo alle 8." }), bottone, errore);
  modulo.onsubmit = async (e) => {
    e.preventDefault();
    bottone.disabled = true;
    errore.textContent = "";
    try {
      // Il permesso va chiesto per primo, subito dopo il tocco: altrimenti iPhone lo rifiuta
      if ((await Notification.requestPermission()) !== "granted") throw new Error("Le notifiche sono bloccate. Consentile nelle impostazioni del telefono per questa pagina e riprova.");
      const reg = await Promise.race([
        navigator.serviceWorker.ready,
        new Promise((_, no) => setTimeout(() => no(new Error("La pagina non si è caricata del tutto. Chiudila, riaprila e riprova.")), 10000)),
      ]);
      const { chiave } = await chiama("chiave");
      await (await reg.pushManager.getSubscription())?.unsubscribe();
      const iscrizione = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: daB64(chiave) });
      const r = await chiama("iscrivi", { codice: codice.value, tutto: tutto.checked, iscrizione: iscrizione.toJSON() });
      localStorage.setItem(CHIAVE_TOKEN, r.token);
      history.replaceState(null, "", location.pathname);
      await elenco();
    } catch (x) {
      errore.textContent = x.name === "AbortError" ? "Il browser non riesce ad attivare le notifiche. Prova con Chrome." : x.message;
      bottone.disabled = false;
    }
  };
  schermo.replaceChildren(testata(), modulo);
}

async function elenco() {
  const token = localStorage.getItem(CHIAVE_TOKEN);
  let d;
  try {
    d = await chiama("elenco", { token });
  } catch (x) {
    if (x.stato === 401) {
      localStorage.removeItem(CHIAVE_TOKEN);
      return schermataCodice(x.message);
    }
    const riprova = el("button", { textContent: "Riprova", onclick: elenco });
    return schermo.replaceChildren(testata(), el("p", { className: "errore", textContent: x.message }), riprova);
  }
  const nota = el("p", { className: "tenue piccolo", role: "status" });
  const azione = (testo, classe, fai) => {
    const b = el("button", { textContent: testo, className: classe });
    b.onclick = async () => {
      b.disabled = true;
      try { await fai(); } catch (x) { nota.textContent = x.message; }
      b.disabled = false;
    };
    return b;
  };
  const tutto = el("input", { type: "checkbox", id: "tutto", checked: d.tutto });
  tutto.onchange = () => chiama("preferenza", { token, tutto: tutto.checked }).then(() => (nota.textContent = "Scelta salvata."), (x) => {
    tutto.checked = !tutto.checked;
    nota.textContent = x.message;
  });
  const voci = d.avvisi.map((a) => el("div", { className: "voce" }, el("b", { textContent: a.titolo }), el("div", { textContent: a.testo }),
    el("div", { className: "tenue piccolo", textContent: new Date(a.quando).toLocaleString("it-IT", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "Europe/Rome" }) })));
  schermo.replaceChildren(testata(),
    el("p", { className: "fatto", textContent: `Notifiche attive per ${d.responsabile}` }),
    el("label", { className: "scelta", htmlFor: "tutto" }, tutto, "Avvisami subito anche per timbrature e modifiche ai turni"),
    azione("Manda una prova", "", async () => { await chiama("prova", { token }); nota.textContent = "Prova inviata: deve arrivare entro pochi secondi."; }), nota,
    el("h2", { textContent: "Ultimi avvisi" }), ...(voci.length ? voci : [el("p", { className: "tenue", textContent: "Ancora nessun avviso." })]),
    azione("Scollega questo telefono", "testo", async () => {
      if (!confirm("Non riceverai più avvisi su questo telefono. Continuo?")) return;
      await chiama("scollega", { token });
      localStorage.removeItem(CHIAVE_TOKEN);
      await (await (await navigator.serviceWorker.ready).pushManager.getSubscription())?.unsubscribe();
      schermataCodice();
    }));
}

if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
if (iphone && !daHome) istruzioniIphone();
else if (!("serviceWorker" in navigator && "PushManager" in window && "Notification" in window)) {
  schermo.replaceChildren(testata(), el("p", { className: "errore", textContent: "Questo browser non supporta le notifiche. Apri il link con Chrome, oppure aggiorna il telefono." }));
} else if (localStorage.getItem(CHIAVE_TOKEN) && !codiceNelLink) elenco();
else schermataCodice();
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && localStorage.getItem(CHIAVE_TOKEN) && !document.querySelector("form")) elenco();
});

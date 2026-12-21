"use strict";
// Posizione durante il turno: solo tra entrata e uscita, solo se accesa dal gestionale, sempre visibile all'operatore.
// Nell'app installata (window.NATIVO) funziona a schermo spento; dal browser no, quindi lo schermo resta acceso.

const sorveglianza = (() => {
  const INTERVALLO = 60000; // un punto e un invio al minuto
  const MASSIMO = 600; // punti tenuti da parte senza rete
  let stato = { attivo: false }, turno = null, timer = null, blocco = null;
  let coda = [], ultimo = null, ultimoInvio = null, problema = null, inviando = null;
  let fermaGps = null, negata = false, avviata = false, avvisata = null, ultimoPunto = null;

  const salva = () => { try { localStorage.setItem("gufi_punti", JSON.stringify({ turno, coda })); } catch { /* memoria piena o privata */ } };

  function imposta(nuovo) {
    stato = nuovo;
    const id = nuovo.attivo && nuovo.informativa ? nuovo.id_turno : null;
    if (id === turno && avviata) return programmaVerifiche();
    avviata = true;
    let sospesi = [];
    try {
      const v = JSON.parse(localStorage.getItem("gufi_punti"));
      if (id && v?.turno === id) sospesi = v.coda; // app riaperta a metà turno
    } catch { /* nessun punto in sospeso */ }
    ferma();
    if (!id) return;
    turno = id;
    coda = sospesi;
    salva();
    if (window.NATIVO) NATIVO.preparaNotifiche().then(programmaVerifiche).catch(() => {});
    giro();
    timer = setInterval(giro, INTERVALLO);
    tieniAcceso();
  }

  // Lettura a intervalli fissi: seguire solo i movimenti non darebbe segnale quando l'operatore è fermo.
  function leggi() {
    const id = turno;
    return new Promise((fine) => {
      if (!navigator.geolocation) { problema = "Questo telefono non fornisce la posizione."; return fine(); }
      navigator.geolocation.getCurrentPosition((p) => {
        if (turno === id) {
          problema = null;
          coda.push({ lat: p.coords.latitude, lon: p.coords.longitude, precisione: p.coords.accuracy, ora: Date.now() });
          if (coda.length > MASSIMO) coda.shift();
          salva();
        }
        fine();
      }, (e) => {
        problema = e.code === 1 ? "Posizione bloccata: consentila nelle impostazioni del telefono." : "Posizione non trovata: controlla che il GPS sia attivo.";
        fine();
      }, { enableHighAccuracy: true, maximumAge: 0, timeout: 40000 });
    });
  }
  // App installata: il telefono manda la posizione di continuo, se ne tiene una al minuto.
  function segui() {
    if (fermaGps || negata) return;
    const id = turno;
    fermaGps = NATIVO.segui((p, errore) => {
      if (turno !== id) return;
      if (errore) {
        problema = errore.code === "NOT_AUTHORIZED" ? "Accendi la posizione del telefono e consentila a questa app." : "Posizione non trovata: controlla che il GPS sia attivo.";
        negata = errore.code === "NOT_AUTHORIZED"; // si ritenta quando l'operatore riapre l'app
        fermaGps?.();
        fermaGps = null;
        return mostra();
      }
      const ora = Date.now();
      if (!problema && ultimoPunto && ora - ultimoPunto < INTERVALLO - 2000) return;
      problema = null;
      coda.push({ ...p, ora });
      if (coda.length > MASSIMO) coda.shift();
      ultimoPunto = ora;
      salva();
      invia();
    });
  }

  // Le notifiche programmate arrivano anche senza rete; quella immediata parte appena il server apre la verifica.
  function programmaVerifiche() {
    if (!window.NATIVO || !turno || !stato.prossima) return;
    const { numero, tra_secondi } = stato.prossima;
    const elenco = Array.from({ length: Math.min(40, Math.ceil(1440 / stato.ogni)) }, (_, i) => ({ numero: numero + i, quando: Date.now() + (tra_secondi + i * stato.ogni * 60 + 120) * 1000 }));
    const id = turno;
    NATIVO.annullaNotifiche().then(() => { if (turno === id) return NATIVO.notifica(elenco); }).catch(() => {});
  }

  const giro = () => { ultimo = Date.now();
    if (!window.NATIVO) return leggi().then(invia);
    segui();
    return invia();
  };

  function invia() {
    // Si continua finché la coda è vuota: un punto arrivato durante l'invio non deve aspettare.
    inviando ??= (async () => {
      try { while (await inviaBlocco()); } catch { /* senza rete i punti restano in coda */ }
      mostra();
    })().finally(() => { inviando = null; });
    return inviando;
  }

  async function inviaBlocco() {
    if (!turno) return false;
    const id = turno, blocchi = coda.slice(0, 200);
    const r = await chiama("posizioni", { id_turno: id, punti: blocchi.map(({ ora, ...p }) => ({ ...p, secondi_fa: Math.max(0, (Date.now() - ora) / 1000) })) });
    if (turno !== id) return false;
    coda.splice(0, blocchi.length);
    salva();
    if (blocchi.length) ultimoInvio = Date.now();
    const firma = () => JSON.stringify([stato.verifica?.numero, stato.id_turno, stato.attivo]);
    const prima = firma();
    stato = r.controllo;
    if (dati) dati.controllo = r.controllo;
    if (window.NATIVO && stato.verifica && avvisata !== `${id}/${stato.verifica.numero}`) {
      avvisata = `${id}/${stato.verifica.numero}`;
      (document.hidden ? NATIVO.notifica([{ numero: stato.verifica.numero }]) : NATIVO.annullaNotifica(stato.verifica.numero)).catch(() => {});
    }
    if (prima !== firma() && dati && !pannello.open) {
      if (stato.verifica) navigator.vibrate?.([300, 150, 300]);
      if (stato.id_turno !== id) aggiorna().catch(() => {});
      else disegna();
    }
    return coda.length > 0;
  }

  async function tieniAcceso() {
    if (window.NATIVO) return;
    try { if (turno && !document.hidden) blocco = await navigator.wakeLock?.request("screen"); } catch { /* batteria scarica o non supportato */ }
  }

  function ferma() {
    clearInterval(timer);
    fermaGps?.();
    fermaGps = null;
    negata = false;
    if (window.NATIVO) NATIVO.annullaNotifiche().catch(() => {});
    blocco?.release?.().catch(() => {});
    timer = blocco = turno = ultimo = ultimoPunto = ultimoInvio = problema = null;
    coda = [];
    try { localStorage.removeItem("gufi_punti"); } catch { /* niente da togliere */ }
  }

  function testoStato() {
    if (problema) return ["no", problema];
    if (coda.length && ultimoInvio && Date.now() - ultimoInvio > 150000) return ["no", "Senza rete: gli spostamenti vengono inviati appena torna."];
    if (!ultimoInvio) return ["", "Avvio la condivisione della posizione…"];
    const ora = new Date(ultimoInvio).toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" });
    return ["ok", `Posizione condivisa, ultimo invio alle ${ora}. ${window.NATIVO ? "Puoi bloccare il telefono, ma non chiudere l'app." : "Tieni aperta l'app durante il turno."}`];
  }
  function riquadro() {
    const [classe, testo] = testoStato();
    return el("div", { class: `sorveglianza piccolo ${classe}` }, el("div", {}, testo,
      problema && window.NATIVO ? el("button", { type: "button", class: "testo", onclick: () => NATIVO.apriImpostazioni() }, "Apri le impostazioni") : null));
  }
  function mostra() {
    document.querySelector(".sorveglianza")?.replaceWith(riquadro());
  }

  document.addEventListener("visibilitychange", () => { if (!document.hidden && turno) { negata = false; tieniAcceso(); if (Date.now() - ultimo > 20000) giro(); } });
  addEventListener("online", () => invia());
  return { imposta, invia, ferma, riquadro };
})();

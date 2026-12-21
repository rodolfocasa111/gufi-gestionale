"use strict";
// Posizione durante il turno: solo tra entrata e uscita, solo se accesa dal gestionale, sempre visibile all'operatore.
// Un sito non può leggere la posizione a schermo spento: per questo l'app tiene lo schermo acceso.

const sorveglianza = (() => {
  const INTERVALLO = 60000; // un punto e un invio al minuto
  const MASSIMO = 600; // punti tenuti da parte senza rete
  let stato = { attivo: false }, turno = null, timer = null, blocco = null;
  let coda = [], ultimo = null, ultimoInvio = null, problema = null, inviando = null;

  const salva = () => { try { localStorage.setItem("gufi_punti", JSON.stringify({ turno, coda })); } catch { /* memoria piena o privata */ } };

  function imposta(nuovo) {
    stato = nuovo;
    const id = nuovo.attivo && nuovo.informativa ? nuovo.id_turno : null;
    if (id === turno) return;
    ferma();
    if (!id) return;
    turno = id;
    try {
      const v = JSON.parse(localStorage.getItem("gufi_punti"));
      if (v?.turno === id) coda = v.coda;
    } catch { /* nessun punto in sospeso */ }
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
  const giro = () => { ultimo = Date.now(); return leggi().then(invia); };

  function invia() {
    inviando ??= (async () => {
      if (!turno) return;
      const id = turno, blocchi = coda.slice(0, 200);
      try {
        const r = await chiama("posizioni", { id_turno: id, punti: blocchi.map(({ ora, ...p }) => ({ ...p, secondi_fa: Math.max(0, (Date.now() - ora) / 1000) })) });
        if (turno !== id) return;
        coda = coda.slice(blocchi.length);
        salva();
        if (blocchi.length) ultimoInvio = Date.now();
        const prima = JSON.stringify([stato.verifica?.numero, stato.id_turno, stato.attivo]);
        stato = r.controllo;
        if (dati) dati.controllo = r.controllo;
        const cambiato = prima !== JSON.stringify([stato.verifica?.numero, stato.id_turno, stato.attivo]);
        if (cambiato && dati && !pannello.open) {
          if (stato.verifica) navigator.vibrate?.([300, 150, 300]);
          if (stato.id_turno !== id) aggiorna().catch(() => {});
          else disegna();
        }
      } catch { /* senza rete i punti restano in coda */ }
      mostra();
    })().finally(() => { inviando = null; });
    return inviando;
  }

  async function tieniAcceso() {
    try { if (turno && !document.hidden) blocco = await navigator.wakeLock?.request("screen"); } catch { /* batteria scarica o non supportato */ }
  }

  function ferma() {
    clearInterval(timer);
    blocco?.release?.().catch(() => {});
    timer = blocco = turno = ultimo = ultimoInvio = problema = null;
    coda = [];
    try { localStorage.removeItem("gufi_punti"); } catch { /* niente da togliere */ }
  }

  function testoStato() {
    if (problema) return ["no", problema];
    if (coda.length && ultimoInvio && Date.now() - ultimoInvio > 150000) return ["no", "Senza rete: gli spostamenti vengono inviati appena torna."];
    if (!ultimoInvio) return ["", "Avvio la condivisione della posizione…"];
    const ora = new Date(ultimoInvio).toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" });
    return ["ok", `Posizione condivisa, ultimo invio alle ${ora}. Tieni aperta l'app durante il turno.`];
  }
  function riquadro() {
    const [classe, testo] = testoStato();
    return el("p", { class: `sorveglianza piccolo ${classe}` }, testo);
  }
  function mostra() {
    document.querySelector(".sorveglianza")?.replaceWith(riquadro());
  }

  document.addEventListener("visibilitychange", () => { if (!document.hidden && turno) { tieniAcceso(); if (Date.now() - ultimo > 20000) giro(); } });
  addEventListener("online", () => invia());
  return { imposta, invia, ferma, riquadro };
})();

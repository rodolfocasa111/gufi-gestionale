// Funzioni che solo l'app installata può offrire: posizione a schermo spento, notifiche, invio in background.
import { Capacitor, CapacitorHttp, registerPlugin } from "@capacitor/core";
import { LocalNotifications } from "@capacitor/local-notifications";

const Posizione = registerPlugin("BackgroundGeolocation");
const CANALE = "verifiche";
const punto = (l) => ({ lat: l.latitude, lon: l.longitude, precisione: l.accuracy, simulata: !!l.simulated });

// Segue la posizione finché non si chiama la funzione restituita.
function osserva(opzioni, ricevi) {
  let finito = false;
  const id = Posizione.addWatcher({ requestPermissions: true, stale: false, distanceFilter: 0, ...opzioni }, (l, errore) => {
    if (finito) return;
    if (errore) ricevi(null, errore);
    else if (l) ricevi(punto(l));
  });
  id.catch((e) => { if (!finito) ricevi(null, e); });
  return () => {
    finito = true;
    return id.then((v) => Posizione.removeWatcher({ id: v })).catch(() => {});
  };
}

if (Capacitor.isNativePlatform()) {
  window.NATIVO = {
    // Prima posizione valida, per entrata, uscita e verifiche.
    posizione(attesa = 40000) {
      return new Promise((ok) => {
        let ferma = () => {};
        const chiudi = (v) => { clearTimeout(t); ok(v); setTimeout(() => ferma(), 0); };
        const t = setTimeout(() => chiudi({ errore: "Posizione non trovata. Prova all'aperto o attiva il GPS." }), attesa);
        ferma = osserva({}, (p, e) => chiudi(e
          ? { errore: e.code === "NOT_AUTHORIZED" ? "Accendi la posizione del telefono e consentila a questa app nelle impostazioni." : "Posizione non trovata. Attiva il GPS." }
          : p));
      });
    },
    segui(ricevi) {
      return osserva({ backgroundTitle: "Turno in corso", backgroundMessage: "La tua posizione è condivisa con i responsabili fino all'uscita." }, ricevi);
    },
    apriImpostazioni: () => Posizione.openSettings(),

    async preparaNotifiche() {
      const p = await LocalNotifications.requestPermissions();
      if (Capacitor.getPlatform() === "android") {
        await LocalNotifications.createChannel({ id: CANALE, name: "Verifiche di presenza", importance: 5, visibility: 1, vibration: true });
      }
      return p.display === "granted";
    },
    // Stesso numero = stessa notifica: quella nuova sostituisce quella programmata.
    notifica: (verifiche) => LocalNotifications.schedule({
      notifications: verifiche.map(({ numero, quando }) => ({
        id: numero, title: "Verifica di presenza", body: "Apri l'app e scatta una foto dalla postazione.", channelId: CANALE,
        ...(quando ? { schedule: { at: new Date(quando), allowWhileIdle: true } } : {}),
      })),
    }),
    annullaNotifica: (numero) => LocalNotifications.cancel({ notifications: [{ id: numero }] }),
    async annullaNotifiche() {
      const { notifications } = await LocalNotifications.getPending();
      if (notifications.length) await LocalNotifications.cancel({ notifications: notifications.map(({ id }) => ({ id })) });
    },

    // Le richieste della pagina vengono rallentate dopo 5 minuti a schermo spento: queste no.
    async invia(url, intestazioni, corpo, attesa) {
      const r = await CapacitorHttp.post({ url, headers: { "Content-Type": "application/json", ...intestazioni }, data: corpo ?? {}, connectTimeout: attesa, readTimeout: attesa });
      return { ok: r.status >= 200 && r.status < 300, status: r.status, dati: typeof r.data === "string" ? JSON.parse(r.data) : r.data };
    },
  };
}

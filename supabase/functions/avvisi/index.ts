// Notifiche ai responsabili: collega i telefoni con un codice creato dal gestionale e manda gli avvisi.
import postgres from "npm:postgres@3.4.5";
import { b64, creaVapid, daB64, type Iscrizione, manda, type Vapid } from "./push.ts";

const sql = postgres(Deno.env.get("SUPABASE_DB_URL")!, { prepare: false, max: 2, idle_timeout: 20 });
const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};
// Solo i servizi di notifica dei browser: la funzione non deve poter chiamare altri indirizzi
const SERVIZI = /^https:\/\/(fcm\.googleapis\.com|[a-z0-9.-]+\.push\.services\.mozilla\.com|web\.push\.apple\.com|[a-z0-9.-]+\.notify\.windows\.com)\//;

class Errore extends Error {
  constructor(public stato: number, messaggio: string) {
    super(messaggio);
  }
}
const risposta = (dati: unknown, stato = 200) =>
  new Response(JSON.stringify(dati), { status: stato, headers: { ...CORS, "Content-Type": "application/json", "Cache-Control": "no-store" } });
const testo = (v: unknown) => (typeof v === "string" ? v.trim() : "");
const sha256 = async (s: string) =>
  Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s))), (x) => x.toString(16).padStart(2, "0")).join("");

async function vapid(): Promise<Vapid> {
  const [r] = await sql`select vapid from app_avvisi_impostazioni where id = 1`;
  if (r.vapid) return r.vapid;
  const nuova = await creaVapid();
  // Se due richieste arrivano insieme vale la prima
  const [s] = await sql`update app_avvisi_impostazioni set vapid = coalesce(vapid, ${sql.json(nuova as never)}) where id = 1 returning vapid`;
  return s.vapid;
}

async function telefono(corpo: Record<string, unknown>) {
  const [r] = await sql`select * from app_avvisi_iscritti where token_hash = ${await sha256(testo(corpo.token))}`;
  if (!r) throw new Errore(401, "Questo telefono non è più collegato. Crea un nuovo codice dal gestionale.");
  return r;
}

async function iscrivi(corpo: Record<string, unknown>, ip: string) {
  const codice = testo(corpo.codice).toUpperCase().replace(/[^A-Z0-9]/g, "");
  const i = (corpo.iscrizione ?? {}) as { endpoint?: unknown; keys?: Record<string, unknown> };
  const endpoint = testo(i.endpoint), p256dh = testo(i.keys?.p256dh), auth = testo(i.keys?.auth);
  let valida = SERVIZI.test(endpoint) && endpoint.length < 2000;
  try {
    valida &&= daB64(p256dh).length === 65 && daB64(auth).length === 16;
  } catch {
    valida = false;
  }
  if (!valida) throw new Errore(400, "Questo browser non è supportato per le notifiche.");

  await sql`delete from app_accessi_falliti where quando < now() - interval '15 minutes'`;
  const [t] = await sql`select count(*) filter (where ip = ${ip})::int as suoi, count(*)::int as tutti from app_accessi_falliti where cognome = ':codice-avvisi:'`;
  if (t.suoi >= 8 || t.tutti >= 100) throw new Errore(429, "Troppi tentativi. Riprova tra 15 minuti.");
  // Il codice vale una volta sola
  const [c] = await sql`delete from app_avvisi_codici where codice_hash = ${await sha256(codice)} and scade > now() returning responsabile`;
  if (!c) {
    await sql`insert into app_accessi_falliti (cognome, ip) values (':codice-avvisi:', ${ip})`;
    throw new Errore(401, "Codice errato o scaduto. Creane uno nuovo dal gestionale.");
  }
  const token = b64(crypto.getRandomValues(new Uint8Array(32)));
  const tutto = corpo.tutto === true;
  await sql`
    insert into app_avvisi_iscritti (responsabile, endpoint, p256dh, auth, tutto, token_hash)
    values (${c.responsabile}, ${endpoint}, ${p256dh}, ${auth}, ${tutto}, ${await sha256(token)})
    on conflict (endpoint) do update set responsabile = excluded.responsabile, p256dh = excluded.p256dh, auth = excluded.auth,
      tutto = excluded.tutto, token_hash = excluded.token_hash, creato = now()`;
  await manda({ titolo: "🦉 Notifiche attive", testo: "Da adesso gli avvisi arrivano su questo telefono.", chiave: "attive" }, { endpoint, p256dh, auth }, await vapid(), true);
  return { token, responsabile: c.responsabile, tutto };
}

async function invia(segreto: string) {
  const [imp] = await sql`select segreto from app_avvisi_impostazioni where id = 1`;
  if (!segreto || (await sha256(segreto)) !== (await sha256(imp.segreto))) throw new Errore(403, "Non consentito.");
  const avvisi = await sql`update app_avvisi set inviato = now() where inviato is null returning *`;
  avvisi.sort((a, b) => Number(a.id) - Number(b.id));
  const iscritti = await sql`select * from app_avvisi_iscritti`;
  const v = await vapid();
  let mandate = 0, fallite = 0;
  await Promise.all(iscritti.map(async (t) => {
    for (const a of avvisi) {
      if (a.tipo === "normale" && !t.tutto) continue;
      const messaggio = { titolo: a.titolo, testo: a.testo, chiave: a.chiave };
      let stato = await manda(messaggio, t as unknown as Iscrizione, v, a.tipo === "urgente");
      if (stato === 0 || stato === 429 || stato >= 500) {
        await new Promise((r) => setTimeout(r, 1500));
        stato = await manda(messaggio, t as unknown as Iscrizione, v, a.tipo === "urgente");
      }
      if (stato === 404 || stato === 410) { // notifiche tolte dal telefono
        await sql`delete from app_avvisi_iscritti where id = ${t.id}`;
        return;
      }
      if (stato >= 200 && stato < 300) mandate++;
      else {
        fallite++;
        console.error("notifica non consegnata", new URL(t.endpoint).host, stato);
      }
    }
  }));
  return { avvisi: avvisi.length, mandate, fallite };
}

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response(null, { headers: CORS });
  try {
    if (req.method !== "POST") throw new Errore(405, "Richiesta non valida.");
    const grezzo = await req.text();
    if (grezzo.length > 10000) throw new Errore(413, "Richiesta troppo grande.");
    let corpo: Record<string, unknown>;
    try {
      corpo = JSON.parse(grezzo) ?? {};
    } catch {
      throw new Errore(400, "Richiesta non valida.");
    }
    const ip = (req.headers.get("x-forwarded-for") ?? "").split(",")[0].trim() || "sconosciuto";
    switch (corpo.azione) {
      case "chiave":
        return risposta({ chiave: (await vapid()).pubblica });
      case "iscrivi":
        return risposta(await iscrivi(corpo, ip));
      case "invia":
        return risposta(await invia(req.headers.get("x-avvisi-segreto") ?? ""));
      case "elenco": {
        const t = await telefono(corpo);
        const avvisi = await sql`select tipo, titolo, testo, quando from app_avvisi where quando >= ${t.creato} order by id desc limit 100`;
        return risposta({ responsabile: t.responsabile, tutto: t.tutto, avvisi });
      }
      case "preferenza": {
        const t = await telefono(corpo);
        await sql`update app_avvisi_iscritti set tutto = ${corpo.tutto === true} where id = ${t.id}`;
        return risposta({ tutto: corpo.tutto === true });
      }
      case "prova": {
        const t = await telefono(corpo);
        const stato = await manda({ titolo: "🦉 Prova", testo: "Le notifiche funzionano.", chiave: "prova" }, t as unknown as Iscrizione, await vapid(), true);
        if (stato < 200 || stato > 299) throw new Errore(502, "La notifica di prova non è partita. Scollega e ricollega il telefono.");
        return risposta({ ok: true });
      }
      case "scollega": {
        const t = await telefono(corpo);
        await sql`delete from app_avvisi_iscritti where id = ${t.id}`;
        return risposta({ ok: true });
      }
      default:
        throw new Errore(400, "Richiesta non valida.");
    }
  } catch (e) {
    if (e instanceof Errore) return risposta({ errore: e.message }, e.stato);
    console.error(e);
    return risposta({ errore: "Errore del server. Riprova tra poco." }, 500);
  }
});

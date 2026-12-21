// Server dell'app operatori: accesso, elenco turni, timbrature e foto.
// L'app sul telefono parla solo con questa funzione e non contiene chiavi del database.
import postgres from "npm:postgres@3.4.5";

const sql = postgres(Deno.env.get("SUPABASE_DB_URL")!, { prepare: false, max: 2, idle_timeout: 20 });
const URL_SB = Deno.env.get("SUPABASE_URL")!;
const CHIAVE = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;
const BUCKET = "foto-turni";

const GIORNI_SESSIONE = 30;
const FOTO_MAX = 4 * 1024 * 1024;
const PBKDF2_GIRI = 600000; // come in gestionale.py
const GPS_ASSENTE = "Non rilevata";

const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

class Errore extends Error {
  constructor(public stato: number, messaggio: string) {
    super(messaggio);
  }
}

function risposta(dati: unknown, stato = 200) {
  return new Response(JSON.stringify(dati), {
    status: stato,
    headers: { ...CORS, "Content-Type": "application/json", "Cache-Control": "no-store" },
  });
}

// --- UTILITÀ ---
const esa = (b: ArrayBuffer | Uint8Array) => Array.from(new Uint8Array(b), (x) => x.toString(16).padStart(2, "0")).join("");
const daEsa = (s: string) => new Uint8Array((s.match(/../g) ?? []).map((x) => parseInt(x, 16)));
const sha256 = async (s: string) => esa(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s)));
const pulisciNome = (s: string) => s.trim().replace(/[^a-zA-Z0-9_-]/g, "_");
const testo = (v: unknown) => (typeof v === "string" ? v.trim() : "");
const timbrato = (v: unknown) => !["", "None"].includes(testo(v));

function uguali(a: string, b: string) {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

function oraItaliana(d = new Date()) {
  const p = Object.fromEntries(
    new Intl.DateTimeFormat("en-GB", {
      timeZone: "Europe/Rome", hourCycle: "h23",
      year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit",
    }).formatToParts(d).map((x) => [x.type, x.value]),
  );
  return {
    iso: `${p.year}-${p.month}-${p.day}`,
    ore: `${p.hour}-${p.minute}-${p.second}`,
    completa: `${p.day}/${p.month}/${p.year} ${p.hour}:${p.minute}:${p.second}`,
  };
}

// --- PASSWORD (stesso formato di gestionale.py) ---
async function pbkdf2(pwd: string, sale: Uint8Array, giri: number) {
  const chiave = await crypto.subtle.importKey("raw", new TextEncoder().encode(pwd), "PBKDF2", false, ["deriveBits"]);
  return esa(await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt: sale as BufferSource, iterations: giri }, chiave, 256));
}

async function cifraPassword(pwd: string) {
  const sale = crypto.getRandomValues(new Uint8Array(16));
  return `pbkdf2$${PBKDF2_GIRI}$${esa(sale)}$${await pbkdf2(pwd, sale, PBKDF2_GIRI)}`;
}

async function passwordCorretta(pwd: string, registrata: string | null) {
  if (!pwd || !registrata?.trim()) return false;
  if (!registrata.startsWith("pbkdf2$")) return uguali(await sha256(pwd), await sha256(registrata.trim()));
  const [, giri, sale, impronta] = registrata.split("$");
  if (!Number(giri) || !sale || !impronta) return false;
  return uguali(await pbkdf2(pwd, daEsa(sale), Number(giri)), impronta);
}

// --- ACCESSO ---
type Operatore = { id: string; cognome: string; nome: string };

function operatore(r: Record<string, string | null>): Operatore {
  const cognome = testo(r.cognome);
  return { id: testo(r.id_guardia), cognome, nome: `${testo(r.nome)} ${cognome}`.trim() };
}

async function registraLog(autore: string, azione: string, dettagli: string) {
  await sql`insert into audit_log (data_ora, autore, azione, dettagli) values (${oraItaliana().completa}, ${autore}, ${azione}, ${dettagli})`;
}

async function accedi(corpo: Record<string, unknown>, ip: string) {
  const cognome = testo(corpo.cognome).toLowerCase();
  const pwd = testo(corpo.password);
  if (!cognome || !pwd) throw new Errore(400, "Inserisci cognome e password.");
  if (cognome.length > 100 || pwd.length > 200) throw new Errore(400, "Cognome o password non validi.");

  await sql`delete from app_accessi_falliti where quando < now() - interval '15 minutes'`;
  const [t] = await sql`
    select count(*) filter (where cognome = ${cognome} and ip = ${ip})::int as stessi,
           count(*) filter (where cognome = ${cognome})::int as sul_cognome,
           count(*) filter (where ip = ${ip})::int as da_ip
    from app_accessi_falliti`;
  if (t.stessi >= 8 || t.sul_cognome >= 40 || t.da_ip >= 40) {
    throw new Errore(429, "Troppi tentativi. Riprova tra 15 minuti.");
  }

  const righe = await sql`select * from dipendenti where lower(trim(cognome)) = ${cognome} order by id_guardia`;
  let trovata;
  for (const r of righe) {
    if (await passwordCorretta(pwd, r.password)) {
      trovata = r;
      break;
    }
  }
  if (!trovata) {
    await sql`insert into app_accessi_falliti (cognome, ip) values (${cognome}, ${ip})`;
    throw new Errore(401, "Cognome o password errati.");
  }

  let registrata: string = trovata.password;
  if (!registrata.startsWith("pbkdf2$")) {
    registrata = await cifraPassword(pwd);
    await sql`update dipendenti set password = ${registrata} where id_guardia = ${trovata.id_guardia}`;
  }

  const token = esa(crypto.getRandomValues(new Uint8Array(32)));
  await sql`delete from app_sessioni where scade < now()`;
  await pulisciPosizioni();
  await sql`
    insert into app_sessioni (token_hash, id_guardia, impronta_password, scade)
    values (${await sha256(token)}, ${trovata.id_guardia}, ${await sha256(registrata)}, now() + ${GIORNI_SESSIONE} * interval '1 day')`;
  const op = operatore(trovata as unknown as Record<string, string>);
  await registraLog(op.nome, "LOGIN_DIPENDENTE", `Accesso ${op.cognome} (app)`);
  return { token, operatore: op };
}

// Cambiare la password o eliminare l'operatore dal gestionale chiude le sue sessioni.
async function sessione(req: Request) {
  const token = (req.headers.get("authorization") ?? "").replace(/^Bearer /, "");
  if (!/^[0-9a-f]{64}$/.test(token)) throw new Errore(401, "Accedi di nuovo.");
  const token_hash = await sha256(token);
  const [r] = await sql`
    select d.*, s.impronta_password from app_sessioni s
    join dipendenti d on d.id_guardia = s.id_guardia
    where s.token_hash = ${token_hash} and s.scade > now()`;
  if (!r || (await sha256(r.password ?? "")) !== r.impronta_password) throw new Errore(401, "Accedi di nuovo.");
  return { op: operatore(r as unknown as Record<string, string>), token_hash };
}

// --- TURNI ---
// Le date dei turni creati dal gestionale sono testo "gg/mm/aaaa"; quelli importati in altri formati restano nel gestionale.
async function elencoTurni(op: Operatore) {
  await pulisciPosizioni();
  const righe = await sql`
    with t as (
      select *, case when data ~ '^\\d{2}/\\d{2}/\\d{4}$' then substr(data,7,4) || '-' || substr(data,4,2) || '-' || substr(data,1,2) end as giorno
      from turni where lower(trim(id_guardia)) = ${op.id.toLowerCase()}
    )
    select t.id_turno, t.giorno, t.cognome_guardia, t.ora_inizio_prevista, t.ora_fine_prevista,
           t.check_in_effettivo, t.check_out_effettivo, t.id_postazione, p.nome_cliente, p.indirizzo_sede
    from t left join postazioni p on trim(p.id_postazione) = trim(t.id_postazione)
    where t.giorno is not null
    order by t.giorno desc, t.ora_inizio_prevista, t.id_turno
    limit 400`;
  const ieri = oraItaliana(new Date(Date.now() - 86400000)).iso;
  const turni = righe.map((r) => ({
    id: r.id_turno,
    giorno: r.giorno,
    postazione: testo(r.nome_cliente) || testo(r.id_postazione) || "Postazione da definire",
    indirizzo: testo(r.indirizzo_sede),
    inizio: testo(r.ora_inizio_prevista),
    fine: testo(r.ora_fine_prevista),
    entrata: timbrato(r.check_in_effettivo) ? testo(r.check_in_effettivo) : null,
    uscita: timbrato(r.check_out_effettivo) ? testo(r.check_out_effettivo) : null,
    mio: !testo(r.cognome_guardia) || testo(r.cognome_guardia).toLowerCase() === op.cognome.toLowerCase(),
  }));
  const daFare = (t: typeof turni[number]) => t.giorno >= ieri && !(t.entrata && t.uscita);
  const pulito = ({ mio: _, ...t }: typeof turni[number]) => t;
  return {
    operatore: op,
    controllo: await statoControllo(op),
    oggi: oraItaliana().iso,
    attivi: turni.filter(daFare).reverse().map(pulito),
    // Alcuni codici sono stati riassegnati: nello storico contano solo i turni con il proprio cognome.
    storico: turni.filter((t) => !daFare(t) && t.mio && t.giorno <= oraItaliana().iso).slice(0, 90).map(pulito),
  };
}

function leggiGps(form: FormData) {
  const lat = parseFloat(testo(form.get("lat"))), lon = parseFloat(testo(form.get("lon")));
  if (!Number.isFinite(lat) || !Number.isFinite(lon) || Math.abs(lat) > 90 || Math.abs(lon) > 180) return GPS_ASSENTE;
  return `${lat.toFixed(6)}, ${lon.toFixed(6)}`;
}

const notaGps = (form: FormData) => (testo(form.get("simulata")) ? " - POSIZIONE FALSIFICATA dal telefono" : "");

async function leggiFoto(form: FormData) {
  const f = form.get("foto");
  if (!(f instanceof File) || f.size === 0) return null;
  if (f.size > FOTO_MAX) throw new Errore(413, "La foto è troppo grande.");
  const b = new Uint8Array(await f.arrayBuffer());
  if (b[0] !== 0xff || b[1] !== 0xd8) throw new Errore(400, "La foto non è valida.");
  return b;
}

async function caricaFoto(op: Operatore, t: Record<string, string>, foto: Uint8Array, nomeTurno: string, tipo: string, gps: string) {
  const ora = oraItaliana();
  const gpsNome = gps === GPS_ASSENTE ? "ND" : gps.replace(", ", "_");
  const percorso = [
    pulisciNome(`${op.id}_${op.nome}`), t.giorno, pulisciNome(t.posto),
    `Turno_${nomeTurno}_${tipo}_Data_${t.giorno}_Ore_${ora.ore}_GPS_${gpsNome}.jpg`,
  ].join("/");
  const r = await fetch(`${URL_SB}/storage/v1/object/${BUCKET}/${percorso}`, {
    method: "POST",
    headers: { Authorization: `Bearer ${CHIAVE}`, apikey: CHIAVE, "Content-Type": "image/jpeg", "x-upsert": "true" },
    body: foto as BodyInit,
  });
  if (!r.ok) {
    console.error("storage", r.status, await r.text());
    throw new Errore(502, "Non sono riuscito a salvare la foto. Riprova.");
  }
  await r.body?.cancel();
  return `${URL_SB}/storage/v1/object/public/${BUCKET}/${percorso}`;
}

async function turnoAperto(op: Operatore, id: string) {
  const [t] = await sql`
    select t.*, coalesce(nullif(trim(p.nome_cliente), ''), t.id_postazione, 'ND') as posto,
           case when t.data ~ '^\\d{2}/\\d{2}/\\d{4}$' then substr(t.data,7,4) || '-' || substr(t.data,4,2) || '-' || substr(t.data,1,2) end as giorno
    from turni t left join postazioni p on trim(p.id_postazione) = trim(t.id_postazione)
    where t.id_turno = ${id} and lower(trim(t.id_guardia)) = ${op.id.toLowerCase()}`;
  if (!t || !t.giorno) throw new Errore(404, "Turno non trovato. Aggiorna l'elenco.");
  const ieri = oraItaliana(new Date(Date.now() - 86400000)).iso;
  if (t.giorno < ieri) throw new Errore(409, "Questo turno è chiuso. Contatta il responsabile.");
  return t as unknown as Record<string, string>;
}

async function timbra(op: Operatore, form: FormData) {
  const tipo = testo(form.get("tipo"));
  if (tipo !== "IN" && tipo !== "OUT") throw new Errore(400, "Timbratura non valida.");
  const t = await turnoAperto(op, testo(form.get("id_turno")));
  const entrata = tipo === "IN";
  if (timbrato(entrata ? t.check_in_effettivo : t.check_out_effettivo)) {
    throw new Errore(409, `${entrata ? "Entrata" : "Uscita"} già registrata.`);
  }
  // Due ore di anticipo: chi inizia a mezzanotte arriva il giorno prima.
  if (t.giorno > oraItaliana(new Date(Date.now() + 2 * 3600000)).iso) throw new Errore(409, "Potrai timbrare dal giorno del turno.");

  const gps = leggiGps(form);
  const foto = await leggiFoto(form);
  const link = foto ? await caricaFoto(op, t, foto, pulisciNome(t.id_turno), tipo, gps) : null;
  const ora = oraItaliana().completa;
  const [colOra, colGps] = entrata ? ["check_in_effettivo", "gps_check_in"] : ["check_out_effettivo", "gps_check_out"];
  // La condizione sulla colonna evita la doppia timbratura se si preme due volte.
  const fatto = await sql`
    update turni set ${sql(colOra)} = ${ora}, ${sql(colGps)} = ${gps},
      registrato_da = ${`${op.nome} (${entrata ? "Check-in" : "Check-out"})`},
      foto_postazione = coalesce(${link}, foto_postazione)
    where id_turno = ${t.id_turno} and coalesce(trim(${sql(colOra)}), '') in ('', 'None')
    returning id_turno`;
  if (!fatto.length) throw new Errore(409, `${entrata ? "Entrata" : "Uscita"} già registrata.`);
  await registraLog(op.nome, entrata ? "TIMBRATURA_CHECKIN" : "TIMBRATURA_CHECKOUT", `Turno ${t.id_turno} - ${t.posto} (app)${notaGps(form)}`);
  return { ora, gps };
}

async function fotoExtra(op: Operatore, form: FormData) {
  const t = await turnoAperto(op, testo(form.get("id_turno")));
  const foto = await leggiFoto(form);
  if (!foto) throw new Errore(400, "Scatta prima una foto.");
  const nota = pulisciNome(testo(form.get("nota")).slice(0, 40)) || "Controllo_Extra";
  await caricaFoto(op, t, foto, `${pulisciNome(t.id_turno)}_${nota}`, "EXTRA", leggiGps(form));
  await registraLog(op.nome, "CARICAMENTO_FOTO_EXTRA", `Turno ${t.id_turno} - ${t.posto} (app)`);
  return { ok: true };
}

// --- CONTROLLO DURANTE IL TURNO ---
// Attivo solo tra entrata e uscita, solo se acceso dal gestionale e dopo la presa visione dell'informativa.

async function turnoInCorso(op: Operatore) {
  const ieri = oraItaliana(new Date(Date.now() - 86400000)).iso;
  const [t] = await sql`
    with t as (
      select *, substr(data,7,4) || '-' || substr(data,4,2) || '-' || substr(data,1,2) as giorno,
             to_timestamp(check_in_effettivo, 'DD/MM/YYYY HH24:MI:SS')::timestamp at time zone 'Europe/Rome' as entrata
      from turni
      where lower(trim(id_guardia)) = ${op.id.toLowerCase()} and data ~ '^\\d{2}/\\d{2}/\\d{4}$'
        and check_in_effettivo ~ '^\\d{2}/\\d{2}/\\d{4} \\d{2}:\\d{2}:\\d{2}$'
        and coalesce(trim(check_out_effettivo), '') in ('', 'None')
    )
    select t.id_turno, t.giorno, t.entrata, t.gps_check_in, l.lat, l.lon,
           coalesce(nullif(trim(p.nome_cliente), ''), t.id_postazione, 'ND') as posto
    from t left join postazioni p on trim(p.id_postazione) = trim(t.id_postazione)
           left join app_luoghi l on l.id_postazione = trim(t.id_postazione)
    where t.giorno >= ${ieri} order by t.entrata desc limit 1`;
  return t;
}

const impostazioni = async () => (await sql`select * from app_impostazioni where id = 1`)[0];

function verifica(entrata: Date, minuti: number, risposta: number) {
  const passati = (Date.now() - entrata.getTime()) / 60000;
  const numero = Math.floor(passati / minuti);
  return { numero, restano: risposta - (passati - numero * minuti) };
}

async function statoControllo(op: Operatore) {
  const imp = await impostazioni();
  if (!imp?.attivo) return { attivo: false };
  const [letta] = await sql`select 1 from app_informativa where id_guardia = ${op.id}`;
  const base = { attivo: true, informativa: !!letta, giorni: imp.giorni_conservazione, ogni: imp.minuti_controllo };
  const t = await turnoInCorso(op);
  if (!t) return { ...base, id_turno: null, verifica: null };
  const v = verifica(t.entrata, imp.minuti_controllo, imp.minuti_risposta);
  let aperta = null;
  if (v.numero >= 1 && v.restano > 0) {
    const [fatta] = await sql`select 1 from app_controlli where id_turno = ${t.id_turno} and numero = ${v.numero}`;
    if (!fatta) aperta = { numero: v.numero, minuti: Math.max(1, Math.floor(v.restano)) };
  }
  const minuti = imp.minuti_controllo;
  const prossima = { numero: v.numero + 1, tra_secondi: Math.round((t.entrata.getTime() + (v.numero + 1) * minuti * 60000 - Date.now()) / 1000) };
  return { ...base, id_turno: t.id_turno, verifica: aperta, prossima };
}

function metri(lat1: number, lon1: number, lat2: number, lon2: number) {
  const g = Math.PI / 180;
  const a = Math.sin((lat2 - lat1) * g / 2) ** 2 + Math.cos(lat1 * g) * Math.cos(lat2 * g) * Math.sin((lon2 - lon1) * g / 2) ** 2;
  return Math.round(12742000 * Math.asin(Math.sqrt(a)));
}

function distanzaDa(t: Record<string, unknown>, lat: number, lon: number) {
  if (t.lat != null) return metri(Number(t.lat), Number(t.lon), lat, lon);
  const [a, b] = testo(t.gps_check_in).split(",").map(Number);
  return Number.isFinite(a) && Number.isFinite(b) ? metri(a, b, lat, lon) : null;
}

async function salvaPosizioni(op: Operatore, corpo: Record<string, unknown>) {
  const stato = await statoControllo(op);
  if (!("id_turno" in stato) || !stato.informativa || !stato.id_turno || stato.id_turno !== corpo.id_turno) return { controllo: stato };
  const t = (await turnoInCorso(op))!;
  const adesso = Date.now();
  const righe = (Array.isArray(corpo.punti) ? corpo.punti.slice(0, 200) : []).flatMap((p) => {
    const lat = Number(p?.lat), lon = Number(p?.lon), fa = Number(p?.secondi_fa), pr = Number(p?.precisione);
    if (![lat, lon, fa, pr].every(Number.isFinite) || Math.abs(lat) > 90 || Math.abs(lon) > 180 || fa < 0) return [];
    const quando = new Date(adesso - fa * 1000);
    if (quando < t.entrata) return []; // mai prima dell'entrata
    return [{ id_turno: t.id_turno, id_guardia: op.id, quando, lat, lon, precisione: Math.min(99999, Math.round(Math.abs(pr))), distanza: distanzaDa(t, lat, lon), simulata: p.simulata === true }];
  });
  if (righe.length) await sql`insert into app_posizioni ${sql(righe)} on conflict do nothing`;
  return { controllo: stato, salvati: righe.length };
}

async function rispondiVerifica(op: Operatore, form: FormData) {
  const stato = await statoControllo(op);
  if (!("verifica" in stato) || !stato.verifica || stato.id_turno !== testo(form.get("id_turno"))) {
    throw new Errore(409, "Non c'è nessuna verifica da fare in questo momento.");
  }
  const t = (await turnoInCorso(op))!;
  const foto = await leggiFoto(form);
  if (!foto) throw new Errore(400, "Per la verifica serve una foto.");
  const gps = leggiGps(form);
  const n = stato.verifica.numero;
  const link = await caricaFoto(op, t as unknown as Record<string, string>, foto, `${pulisciNome(t.id_turno)}_Verifica_${n}`, "CONTROLLO", gps);
  const [lat, lon] = gps.split(",").map(Number);
  await sql`
    insert into app_controlli (id_turno, numero, id_guardia, foto, gps, distanza)
    values (${t.id_turno}, ${n}, ${op.id}, ${link}, ${gps}, ${Number.isFinite(lat) ? distanzaDa(t, lat, lon) : null}) on conflict do nothing`;
  await registraLog(op.nome, "VERIFICA_PRESENZA", `Turno ${t.id_turno} - ${t.posto}, verifica ${n} (app)${notaGps(form)}`);
  return { ok: true };
}

async function leggiInformativa(op: Operatore) {
  await sql`insert into app_informativa (id_guardia) values (${op.id}) on conflict do nothing`;
  await registraLog(op.nome, "INFORMATIVA_POSIZIONE", "Presa visione dell'informativa sulla posizione (app)");
  return { ok: true };
}

// Le posizioni più vecchie del periodo scelto vengono eliminate a ogni apertura dell'app.
const pulisciPosizioni = () =>
  sql`delete from app_posizioni where quando < now() - (select giorni_conservazione from app_impostazioni where id = 1) * interval '1 day'`;

export async function gestisci(req: Request): Promise<Response> {
  if (req.method === "OPTIONS") return new Response(null, { headers: CORS });
  try {
    if (req.method !== "POST") throw new Errore(405, "Richiesta non valida.");
    const azione = new URL(req.url).pathname.split("/").pop();
    if (azione === "accedi") {
      const ip = (req.headers.get("x-forwarded-for") ?? "").split(",")[0].trim() || "nd";
      return risposta(await accedi(await req.json().catch(() => ({})), ip));
    }
    const { op, token_hash } = await sessione(req);
    switch (azione) {
      case "turni":
        return risposta(await elencoTurni(op));
      case "timbra":
        return risposta(await timbra(op, await req.formData()));
      case "foto":
        return risposta(await fotoExtra(op, await req.formData()));
      case "posizioni":
        return risposta(await salvaPosizioni(op, await req.json().catch(() => ({}))));
      case "verifica":
        return risposta(await rispondiVerifica(op, await req.formData()));
      case "informativa":
        return risposta(await leggiInformativa(op));
      case "esci":
        await sql`delete from app_sessioni where token_hash = ${token_hash}`;
        return risposta({ ok: true });
      default:
        throw new Errore(404, "Richiesta non valida.");
    }
  } catch (e) {
    if (e instanceof Errore) return risposta({ errore: e.message }, e.stato);
    console.error(e);
    return risposta({ errore: "Servizio momentaneamente non disponibile. Riprova tra poco." }, 500);
  }
}

Deno.serve({ port: Number(Deno.env.get("PORT") ?? 8000) }, gestisci);

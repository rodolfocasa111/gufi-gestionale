// Notifiche push del browser: firma VAPID (RFC 8292) e cifratura aes128gcm (RFC 8291).
export type Iscrizione = { endpoint: string; p256dh: string; auth: string };
export type Vapid = { pubblica: string; privata: JsonWebKey };

const utf8 = new TextEncoder();
export const b64 = (b: ArrayBuffer | Uint8Array) =>
  btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
export const daB64 = (s: string) =>
  Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));

function unisci(...parti: Uint8Array[]) {
  const tutto = new Uint8Array(parti.reduce((n, p) => n + p.length, 0));
  let i = 0;
  for (const p of parti) {
    tutto.set(p, i);
    i += p.length;
  }
  return tutto;
}

async function hkdf(sale: Uint8Array, materiale: Uint8Array, info: Uint8Array, byte: number) {
  const k = await crypto.subtle.importKey("raw", materiale as BufferSource, "HKDF", false, ["deriveBits"]);
  return new Uint8Array(
    await crypto.subtle.deriveBits({ name: "HKDF", hash: "SHA-256", salt: sale as BufferSource, info: info as BufferSource }, k, byte * 8),
  );
}

export async function creaVapid(): Promise<Vapid> {
  const k = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
  return { pubblica: b64(await crypto.subtle.exportKey("raw", k.publicKey)), privata: await crypto.subtle.exportKey("jwk", k.privateKey) };
}

export async function cifra(testo: string, a: Iscrizione) {
  const loro = daB64(a.p256dh);
  const mie = await crypto.subtle.generateKey({ name: "ECDH", namedCurve: "P-256" }, true, ["deriveBits"]);
  const mia = new Uint8Array(await crypto.subtle.exportKey("raw", mie.publicKey));
  const pubblica = await crypto.subtle.importKey("raw", loro as BufferSource, { name: "ECDH", namedCurve: "P-256" }, false, []);
  const comune = new Uint8Array(await crypto.subtle.deriveBits({ name: "ECDH", public: pubblica }, mie.privateKey, 256));
  const ikm = await hkdf(daB64(a.auth), comune, unisci(utf8.encode("WebPush: info\0"), loro, mia), 32);
  const sale = crypto.getRandomValues(new Uint8Array(16));
  const chiave = await hkdf(sale, ikm, utf8.encode("Content-Encoding: aes128gcm\0"), 16);
  const nonce = await hkdf(sale, ikm, utf8.encode("Content-Encoding: nonce\0"), 12);
  const aes = await crypto.subtle.importKey("raw", chiave as BufferSource, "AES-GCM", false, ["encrypt"]);
  const corpo = await crypto.subtle.encrypt({ name: "AES-GCM", iv: nonce as BufferSource }, aes, unisci(utf8.encode(testo), new Uint8Array([2])) as BufferSource);
  return unisci(sale, new Uint8Array([0, 0, 16, 0, mia.length]), mia, new Uint8Array(corpo));
}

export async function firma(endpoint: string, v: Vapid) {
  const parte = (o: unknown) => b64(utf8.encode(JSON.stringify(o)));
  const dati = `${parte({ typ: "JWT", alg: "ES256" })}.${
    parte({ aud: new URL(endpoint).origin, exp: Math.floor(Date.now() / 1000) + 12 * 3600, sub: "https://gufi-della-notte.netlify.app" })
  }`;
  const k = await crypto.subtle.importKey("jwk", v.privata, { name: "ECDSA", namedCurve: "P-256" }, false, ["sign"]);
  return `vapid t=${dati}.${b64(await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, k, utf8.encode(dati)))}, k=${v.pubblica}`;
}

/** Restituisce il codice di risposta del servizio (0 se non raggiungibile). */
export async function manda(messaggio: unknown, a: Iscrizione, v: Vapid, urgente: boolean) {
  try {
    const r = await fetch(a.endpoint, {
      method: "POST",
      headers: {
        Authorization: await firma(a.endpoint, v), "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
        TTL: urgente ? "14400" : "43200", Urgency: urgente ? "high" : "normal",
      },
      body: await cifra(JSON.stringify(messaggio), a) as BodyInit,
      signal: AbortSignal.timeout(10000),
    });
    await r.body?.cancel();
    return r.status;
  } catch {
    return 0;
  }
}

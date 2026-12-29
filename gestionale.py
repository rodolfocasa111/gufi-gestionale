import streamlit as st
import pandas as pd
import pydeck as pdk
import os
import time
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import urllib.parse
import io
import hashlib
import hmac
import secrets
from streamlit_js_eval import get_geolocation
from PIL import Image, ImageOps
from supabase import create_client
import assistente

st.set_page_config(page_title="I Gufi della Notte - Gestione Turni", layout="wide", initial_sidebar_state="expanded")

# --- ASPETTO (colori in .streamlit/config.toml) ---
st.markdown("""<style>
[data-testid="stSidebar"] [role="radiogroup"] { gap: 2px; }
[data-testid="stSidebar"] [role="radiogroup"] label { width: 100%; padding: 9px 12px; border-radius: 4px; }
[data-testid="stSidebar"] [data-testid="stRadioOption"] > div > div:first-child { display: none; }
[data-testid="stSidebar"] [data-testid="stRadio"], [data-testid="stSidebar"] [data-testid="stElementContainer"]:has([role="radiogroup"]) { width: 100%; }
[data-testid="stSidebar"] [role="radiogroup"] label:hover { background: #1a2833; }
[data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) { background: #1f4e6b; }
[data-testid="stSidebar"] [role="radiogroup"] label:has(input:focus-visible) { outline: 2px solid #6fc3df; }
[data-testid="stMainBlockContainer"] { padding-top: 3.5rem; }
.st-key-chat_assistente { position: fixed; right: 28px; bottom: 64px; width: auto; z-index: 1000; }
.st-key-chat_assistente button { box-shadow: 0 4px 16px rgba(12, 20, 27, .3); min-height: 48px; }
[data-testid="stPopoverBody"]:has(.st-key-ass_messaggi) { width: min(460px, calc(100vw - 24px)); max-height: 85vh; }
[data-testid="stTable"] td, [data-testid="stTable"] th { vertical-align: top; font-size: .84rem; line-height: 1.45; padding: 8px 10px; }
[data-testid="stTable"] th { background: #f3f5f7; }
[data-testid="stMetric"] { padding: 12px 16px; }
[data-testid="stMetricValue"] { font-size: 1.7rem; }
</style>""", unsafe_allow_html=True)

# --- SEZIONI DEL PANNELLO RESPONSABILI (nome: icona) ---
VOCE_IMPOSTAZIONI = "Impostazioni"
SEZIONI = {
    "Gestione turni": "edit_calendar",
    "Copertura postazioni": "calendar_view_week",
    "Settimana del dipendente": "person",
    "Mappa in tempo reale": "map",
    "Riepilogo turni": "table_view",
    "Archivio foto": "photo_library",
    "Piano economico": "euro",
    VOCE_IMPOSTAZIONI: "settings",
}
SEZIONI_IMPOSTAZIONI = {
    "Dipendenti": "group",
    "Postazioni": "apartment",
    "Notifiche responsabili": "notifications",
    "Controllo posizione": "location_on",
    "Pulizia archivio": "delete_sweep",
    "Registro modifiche": "history",
}

def con_icona(elenco):
    return lambda voce: f":material/{elenco[voce]}: {voce}"

# --- NOMI DELLE COLONNE NELLE TABELLE ---
COLONNE = {
    "id_turno": "Turno", "data": "Data", "Mese_Anno": "Mese", "id_postazione": "Codice postazione", "nome_cliente": "Postazione",
    "indirizzo_sede": "Indirizzo", "id_guardia": "Codice", "cognome": "Cognome", "nome": "Nome", "email": "Email", "cognome_guardia": "Operatore",
    "ora_inizio_prevista": "Inizio", "ora_fine_prevista": "Fine", "check_in_effettivo": "Entrata", "check_out_effettivo": "Uscita",
    "Ore_Turno": "Ore", "registrato_da": "Registrato da", "data_ora": "Quando", "autore": "Chi", "azione": "Azione", "dettagli": "Dettagli",
}

def tabella(df, colonne=None):
    """Tabella di sola lettura con nomi di colonna leggibili."""
    df = df[[c for c in colonne if c in df.columns]] if colonne else df
    testi = df.select_dtypes(exclude="number").columns
    st.dataframe(df.assign(**{c: df[c].astype(object).where(df[c].notna(), "") for c in testi}).rename(columns=COLONNE), use_container_width=True, hide_index=True)

def titolo(testo, spiegazione):
    st.subheader(testo)
    st.caption(spiegazione)

# --- GESTIONE FUSO ORARIO ITALIA ---
FUSO_ITALIA = ZoneInfo("Europe/Rome")

def ora_italiana():
    return datetime.now(FUSO_ITALIA)

def data_italiana():
    return ora_italiana().date()

# --- CONNESSIONE SUPABASE ---
@st.cache_resource
def init_supabase():
    url = st.secrets["SUPABASE_URL"]
    key = st.secrets["SUPABASE_KEY"]
    return create_client(url, key)

supabase = init_supabase()
BUCKET_FOTO = "foto-turni"
# Le foto precedenti sono state tolte da Supabase e conservate in ZIP: i loro link non si aprono più
FOTO_DAL = "2026-12-01"

def foto_disponibile(url):
    giorno = re.search(r"/(\d{4}-\d{2}-\d{2})/", url)
    return bool(giorno) and giorno[1] >= FOTO_DAL

# --- CONFIGURAZIONI & SICUREZZA ---
TIMEOUT_MINUTI = 15

# Le password dei responsabili stanno SOLO in st.secrets (ADMIN_PWD_TIZIANA, ADMIN_PWD_RINO).
# Il codice è pubblico su GitHub: non scrivere mai qui una password, nemmeno di riserva.
CREDENZIALI_ADMIN = {
    "tiziana": {
        "password": str(st.secrets.get("ADMIN_PWD_TIZIANA", "")).strip(),
        "nome": "Tiziana (Direttore Generale)"
    },
    "rino": {
        "password": str(st.secrets.get("ADMIN_PWD_RINO", "")).strip(),
        "nome": "Rino (Capo Reparto)"
    }
}

GIORNI_IT = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"]
GIORNI_BREVI = ["Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom"]

# Controllo Inattività Sessione (15 minuti)
ora_attuale_ts = time.time()
if "ultimo_accesso" in st.session_state:
    if (ora_attuale_ts - st.session_state["ultimo_accesso"]) > (TIMEOUT_MINUTI * 60):
        st.session_state["autenticato"] = False
        st.session_state["ruolo"] = ""
        st.session_state["utente_corrente"] = None
        st.warning("Sessione scaduta per inattività (15 minuti). Effettua nuovamente l'accesso.")

st.session_state["ultimo_accesso"] = ora_attuale_ts

if "autenticato" not in st.session_state:
    st.session_state["autenticato"] = False
    st.session_state["ruolo"] = ""
    st.session_state["utente_corrente"] = None

def pulisci_nome(testo):
    return re.sub(r'[^a-zA-Z0-9_-]', '_', str(testo).strip())

# --- PASSWORD DIPENDENTI (salvate cifrate, non più leggibili) ---
PBKDF2_GIRI = 600000

def cifra_password(pwd):
    sale = secrets.token_hex(16)
    impronta = hashlib.pbkdf2_hmac("sha256", pwd.encode(), bytes.fromhex(sale), PBKDF2_GIRI).hex()
    return f"pbkdf2${PBKDF2_GIRI}${sale}${impronta}"

def password_cifrata(valore):
    return isinstance(valore, str) and valore.startswith("pbkdf2$")

def password_corretta(pwd, registrata):
    # Senza password registrata non si entra: va impostata da un responsabile
    if not pwd or not isinstance(registrata, str) or not registrata.strip():
        return False
    if password_cifrata(registrata):
        try:
            _, giri, sale, impronta = registrata.split("$")
            calcolata = hashlib.pbkdf2_hmac("sha256", pwd.encode(), bytes.fromhex(sale), int(giri)).hex()
        except ValueError:
            return False
        return hmac.compare_digest(calcolata, impronta)
    return hmac.compare_digest(pwd.encode(), registrata.strip().encode())

def registra_log(autore, azione, dettagli):
    adesso_str = ora_italiana().strftime("%d/%m/%Y %H:%M:%S")
    try:
        supabase.table("audit_log").insert({
            "data_ora": adesso_str,
            "autore": autore,
            "azione": azione,
            "dettagli": dettagli
        }).execute()
    except Exception as e:
        st.error(f"Errore registrazione log: {e}")

# --- PARSER DATA ROBUSTO ---
def analizza_data_completa(val):
    if pd.isna(val) or not str(val).strip():
        return None
    s = str(val).strip().lower()
    for g in ['lunedì', 'martedì', 'mercoledì', 'giovedì', 'venerdì', 'sabato', 'domenica']:
        s = s.replace(g, '').strip()

    mesi = {
        'gennaio': '01', 'febbraio': '02', 'marzo': '03', 'aprile': '04',
        'maggio': '05', 'giugno': '06', 'luglio': '07', 'agosto': '08',
        'settembre': '09', 'ottobre': '10', 'novembre': '11', 'dicembre': '12'
    }
    for m_it, m_num in mesi.items():
        if m_it in s:
            s = s.replace(m_it, m_num)
            break

    s = s.replace("-", "/").replace(".", "/")
    parti = s.split()

    if len(parti) >= 3 and parti[0].isdigit() and parti[1].isdigit() and parti[2].isdigit():
        s_data = f"{int(parti[0]):02d}/{int(parti[1]):02d}/{parti[2]}"
    else:
        s_data = parti[0] if parti else s

    for fmt in ['%d/%m/%Y', '%Y-%m-%d', '%m/%d/%Y']:
        try:
            return datetime.strptime(s_data, fmt).date()
        except Exception:
            pass
    try:
        dt = pd.to_datetime(val, dayfirst=True, errors='coerce')
        if pd.notna(dt):
            return dt.date()
    except Exception:
        pass
    return None

# --- LETTURA A PAGINE (supera il limite di 1000 righe di Supabase) ---
def leggi_tutto(tabella, ordine=None, pagina=1000):
    tutte = []
    inizio = 0
    while True:
        query = supabase.table(tabella).select("*")
        if ordine:
            query = query.order(ordine)
        query = query.range(inizio, inizio + pagina - 1)
        try:
            res = query.execute()
        except Exception:
            # Subito dopo un riavvio il database può rifiutare la prima lettura: si riprova una volta
            time.sleep(1)
            res = query.execute()
        blocco = res.data or []
        tutte.extend(blocco)
        if len(blocco) < pagina:
            break
        inizio += pagina
    return tutte

# --- CARICAMENTO DATI DA SUPABASE ---
def carica_dati():
    df_dip = pd.DataFrame(leggi_tutto("dipendenti", ordine="id_guardia"))
    if df_dip.empty:
        df_dip = pd.DataFrame(columns=['id_guardia', 'cognome', 'nome', 'email', 'password'])

    df_post = pd.DataFrame(leggi_tutto("postazioni", ordine="id_postazione"))
    if not df_post.empty and 'id_postazione' in df_post.columns:
        df_post = df_post.sort_values(by='id_postazione', ascending=True)
    else:
        df_post = pd.DataFrame(columns=['id_postazione', 'nome_cliente', 'indirizzo_sede'])

    df_turni = pd.DataFrame(leggi_tutto("turni", ordine="id_turno"))
    if df_turni.empty:
        df_turni = pd.DataFrame(columns=[
            'id_turno', 'data', 'id_guardia', 'cognome_guardia', 'id_postazione',
            'ora_inizio_prevista', 'ora_fine_prevista', 'check_in_effettivo',
            'check_out_effettivo', 'gps_check_in', 'gps_check_out',
            'foto_postazione', 'registrato_da'
        ])

    # Normalizza gli ID postazione (spazi iniziali/finali) per i confronti
    if 'id_postazione' in df_turni.columns:
        df_turni['id_postazione'] = df_turni['id_postazione'].fillna('').astype(str).str.strip()
    if 'id_postazione' in df_post.columns:
        df_post['id_postazione'] = df_post['id_postazione'].fillna('').astype(str).str.strip()

    # Aggiungi colonna data_dt standardizzata
    if not df_turni.empty and 'data' in df_turni.columns:
        df_turni['data_dt'] = df_turni['data'].apply(analizza_data_completa)
        df_turni['Mese_Anno'] = df_turni['data_dt'].apply(lambda d: d.strftime("%m/%Y") if pd.notna(d) else "Non riconosciuto")
    else:
        df_turni['data_dt'] = None
        df_turni['Mese_Anno'] = "Non riconosciuto"

    return df_turni, df_dip, df_post

df_turni, df_dip, df_post = carica_dati()

# --- MAPPATURA AUTOMATICA COGNOMI ---
mappa_id_cognome = {}
if not df_dip.empty:
    for _, r_d in df_dip.iterrows():
        id_g = str(r_d['id_guardia']).strip().lower()
        cogn = str(r_d['cognome']).strip()
        if id_g:
            mappa_id_cognome[id_g] = cogn

# --- MAPPATURA POSTAZIONI ---
mappa_id_postazione = {}
if not df_post.empty:
    for _, r_p in df_post.iterrows():
        mappa_id_postazione[str(r_p['id_postazione']).strip()] = str(r_p.get('nome_cliente', '')).strip()

def nome_postazione_da_id(id_p):
    id_p = str(id_p).strip()
    return mappa_id_postazione.get(id_p, id_p if id_p else "N/D")

def risolvi_cognome_effettivo(r):
    val_cogn = str(r.get('cognome_guardia', '')).strip()
    val_id = str(r.get('id_guardia', '')).strip().lower()

    if val_cogn.lower() in mappa_id_cognome:
        return mappa_id_cognome[val_cogn.lower()]
    if val_id in mappa_id_cognome:
        return mappa_id_cognome[val_id]
    if "-" in val_cogn:
        parti = val_cogn.split("-")
        possibile_id = parti[0].strip().lower()
        if possibile_id in mappa_id_cognome:
            return mappa_id_cognome[possibile_id]
        return parti[-1].strip()

    return val_cogn if val_cogn else "N/D"

if not df_turni.empty:
    df_turni['cognome_guardia'] = df_turni.apply(risolvi_cognome_effettivo, axis=1)

# --- COMPRESSIONE FOTO (riduce lo spazio occupato su Supabase Storage) ---
FOTO_LATO_MAX = 1600
FOTO_QUALITA_JPEG = 70
SOGLIA_FOTO_PESANTE = 450 * 1024

def comprimi_foto(file_bytes):
    try:
        img = Image.open(io.BytesIO(file_bytes))
        img = ImageOps.exif_transpose(img)
        exif = img.getexif()
        if img.mode != "RGB":
            img = img.convert("RGB")
        img.thumbnail((FOTO_LATO_MAX, FOTO_LATO_MAX))
        buffer = io.BytesIO()
        img.save(buffer, format="JPEG", quality=FOTO_QUALITA_JPEG, optimize=True, exif=exif)
        compressa = buffer.getvalue()
        return compressa if len(compressa) < len(file_bytes) else file_bytes
    except Exception:
        return file_bytes

def elenca_tutte_le_foto(percorso=""):
    foto = []
    for item in lista_storage(percorso):
        nome = item.get("name")
        if not nome:
            continue
        path_item = f"{percorso}/{nome}" if percorso else nome
        if item.get("id") is None:
            foto.extend(elenca_tutte_le_foto(path_item))
        else:
            foto.append({"path": path_item, "size": int((item.get("metadata") or {}).get("size") or 0)})
    return foto

# --- SALVATAGGIO FOTO CON STRUTTURA REALE ---
def salva_foto_su_storage(file_foto, giorno_data, nome_postazione, id_guardia, nome_guardia, id_turno, tipo_timbratura, gps):
    cartella_operatore = pulisci_nome(f"{id_guardia}_{nome_guardia}")
    giorno_str = giorno_data.strftime("%Y-%m-%d") if isinstance(giorno_data, (date, datetime)) else data_italiana().strftime("%Y-%m-%d")
    cartella_data = giorno_str
    cartella_posizione = pulisci_nome(nome_postazione)

    data_ora_scatto = ora_italiana()
    orario_str = data_ora_scatto.strftime('%H-%M-%S')
    gps_info = gps.replace(", ", "_") if gps != GPS_ASSENTE else "ND"

    nome_file = f"Turno_{pulisci_nome(id_turno)}_{tipo_timbratura}_Data_{giorno_str}_Ore_{orario_str}_GPS_{gps_info}.jpg"
    path_remoto = f"{cartella_operatore}/{cartella_data}/{cartella_posizione}/{nome_file}"

    file_bytes = comprimi_foto(file_foto.getvalue())
    try:
        supabase.storage.from_(BUCKET_FOTO).upload(
            path=path_remoto,
            file=file_bytes,
            file_options={"content-type": "image/jpeg", "upsert": "true"}
        )
    except Exception:
        try:
            supabase.storage.from_(BUCKET_FOTO).update(
                path=path_remoto,
                file=file_bytes,
                file_options={"content-type": "image/jpeg"}
            )
        except Exception as e_up:
            st.error(f"Errore nel caricamento della foto: {e_up}")
            raise e_up

    url_pubblico = supabase.storage.from_(BUCKET_FOTO).get_public_url(path_remoto)
    return url_pubblico

# --- LETTURA CARTELLE STORAGE (supera il limite di 100 elementi di Supabase) ---
def lista_storage(percorso="", pagina=1000):
    tutti = []
    inizio = 0
    while True:
        blocco = supabase.storage.from_(BUCKET_FOTO).list(percorso, {
            "limit": pagina,
            "offset": inizio,
            "sortBy": {"column": "name", "order": "asc"}
        }) or []
        tutti.extend(blocco)
        if len(blocco) < pagina:
            break
        inizio += pagina
    return tutti

# --- POSIZIONE GPS REALE DEL TELEFONO ---
GPS_ASSENTE = "Non rilevata"
GPS_VALIDITA_SEC = 600

def rileva_gps():
    """Chiede la posizione al telefono. Restituisce (coordinate o GPS_ASSENTE, scaduta)."""
    giro = st.session_state.setdefault("gps_giro", 0)
    risposta = get_geolocation(component_key=f"gps_{giro}")
    coords = (risposta or {}).get("coords")
    if coords:
        eta = time.time() - float(risposta.get("timestamp") or 0) / 1000
        testo = f"{coords['latitude']:.6f}, {coords['longitude']:.6f}"
        scaduta = eta > GPS_VALIDITA_SEC
        if scaduta:
            st.info("La posizione rilevata è vecchia: premi «Rileva di nuovo la posizione».")
        else:
            st.success(f"Posizione rilevata: {testo} (precisione circa {coords.get('accuracy') or 0:.0f} m)")
    else:
        testo, scaduta = GPS_ASSENTE, False
        st.warning("Posizione non rilevata: attiva il GPS e consenti la posizione nel browser. Se timbri adesso, il turno risulterà senza posizione.")
    if st.button("Rileva di nuovo la posizione", key="btn_gps"):
        st.session_state["gps_giro"] = giro + 1
        st.rerun()
    return testo, scaduta

def calcola_ore(ora_inizio, ora_fine):
    """Ore tra due orari, anche scritti 17.00 o 24:00. Accetta anche le timbrature 'gg/mm/aaaa HH:MM:SS'."""
    def in_ore(valore):
        parti = str(valore).split()
        m = re.fullmatch(r"(\d{1,2})[:.,](\d{2})(?:[:.,](\d{2}))?", parti[-1]) if parti else None
        if not m or int(m[1]) > 24 or int(m[2]) > 59:
            return None
        return int(m[1]) % 24 + int(m[2]) / 60 + int(m[3] or 0) / 3600
    ini, fin = in_ore(ora_inizio), in_ore(ora_fine)
    if ini is None or fin is None:
        return 0.0
    return round((fin - ini) % 24, 2)

def timbrato(valore):
    return pd.notna(valore) and str(valore).strip() != '' and str(valore).strip() != 'None'

def estrai_ore_t(r):
    cin, cout = r.get('check_in_effettivo'), r.get('check_out_effettivo')
    if timbrato(cin) and timbrato(cout):
        return calcola_ore(cin, cout)
    return calcola_ore(r.get('ora_inizio_prevista', '00:00'), r.get('ora_fine_prevista', '00:00'))

# --- FUNZIONI VISTA SETTIMANALE DIPENDENTE ---
# --- CONTROLLO IN TEMPO REALE (posizioni e verifiche inviate dall'app operatori) ---
MINUTI_SEGNALE_ASSENTE = 10

def leggi_posizioni(id_turno):
    righe, inizio = [], 0
    while True:
        blocco = supabase.table("app_posizioni").select("quando,lat,lon,precisione,distanza,simulata").eq("id_turno", id_turno).order("quando").range(inizio, inizio + 999).execute().data
        righe += blocco
        if len(blocco) < 1000:
            break
        inizio += 1000
    df = pd.DataFrame(righe, columns=["quando", "lat", "lon", "precisione", "distanza", "simulata"])
    df["quando"] = pd.to_datetime(df["quando"], format="ISO8601", utc=True).dt.tz_convert(FUSO_ITALIA)
    return df

def ora_timbratura(valore):
    try:
        return datetime.strptime(" ".join(str(valore).split()), "%d/%m/%Y %H:%M:%S").replace(tzinfo=FUSO_ITALIA)
    except ValueError:
        return None

def fuori_zona(df, raggio):
    """La precisione del GPS viene tolta dalla distanza, per non segnalare chi è al suo posto con un segnale debole."""
    return (pd.to_numeric(df["distanza"], errors="coerce") - df["precisione"]) > raggio

def eventi_turno(df, entrata, fine, raggio, minuti_verifica, minuti_risposta, verifiche):
    """Elenco cronologico: segnale mancante, uscite dalla zona e verifiche di presenza."""
    eventi = []
    tempi = [entrata] + list(df["quando"]) + [fine]
    for a, b in zip(tempi, tempi[1:]):
        minuti = int((b - a).total_seconds() // 60)
        if minuti >= MINUTI_SEGNALE_ASSENTE:
            eventi.append((a, "🔴 Segnale assente", f"dalle {a:%H:%M} alle {b:%H:%M} ({minuti} minuti)"))
    falsa = df["simulata"].astype(bool)
    for _, gruppo in df[falsa].groupby((falsa != falsa.shift()).cumsum()[falsa]):
        a, b = gruppo["quando"].iloc[0], gruppo["quando"].iloc[-1]
        eventi.append((a, "🔴 Posizione falsificata", f"dalle {a:%H:%M} alle {b:%H:%M}: il telefono usa un'app che finge la posizione"))
    fuori = fuori_zona(df, raggio)
    for _, gruppo in df[fuori].groupby((fuori != fuori.shift()).cumsum()[fuori]):
        a, b = gruppo["quando"].iloc[0], gruppo["quando"].iloc[-1]
        eventi.append((a, "🟠 Lontano dalla postazione", f"dalle {a:%H:%M} alle {b:%H:%M}, fino a {int(gruppo['distanza'].max())} metri"))
    fatte = {v["numero"]: v for v in verifiche}
    numero = 1
    while entrata + timedelta(minutes=numero * minuti_verifica) <= fine:
        dovuta = entrata + timedelta(minutes=numero * minuti_verifica)
        v = fatte.get(numero)
        if v:
            quando = pd.to_datetime(v["quando"], utc=True).tz_convert(FUSO_ITALIA)
            dist = "posizione non rilevata" if v["distanza"] is None else f"a {v['distanza']} metri"
            eventi.append((quando, "🟢 Verifica eseguita", f"alle {quando:%H:%M}, {dist}"))
        elif dovuta + timedelta(minutes=minuti_risposta) <= fine:
            eventi.append((dovuta, "🔴 Verifica mancata", f"richiesta alle {dovuta:%H:%M}"))
        numero += 1
    return sorted(eventi, key=lambda e: e[0])

def turni_con_entrata():
    """Turni recenti con l'entrata registrata, letti al momento."""
    res = supabase.table("turni").select("*").neq("check_in_effettivo", "").order("created_at", desc=True).limit(1000).execute()
    minimo = data_italiana() - timedelta(days=30)
    righe = []
    for t in res.data:
        entrata, giorno = ora_timbratura(t.get("check_in_effettivo")), analizza_data_completa(t.get("data"))
        if entrata and giorno and giorno >= minimo:
            righe.append({**t, "entrata": entrata, "giorno": giorno, "uscita": ora_timbratura(t.get("check_out_effettivo"))})
    return sorted(righe, key=lambda t: t["entrata"], reverse=True)

def nome_turno(t):
    return f"{t['cognome_guardia'] or t['id_guardia']} — {nome_postazione_da_id(t['id_postazione'])}"

def raggi_postazioni():
    return {l["id_postazione"]: l["raggio_metri"] for l in supabase.table("app_luoghi").select("*").execute().data if l["raggio_metri"]}

def raggio_turno(t, imp, raggi):
    """Distanza massima della postazione, se impostata; altrimenti quella generale."""
    return raggi.get(str(t["id_postazione"]).strip(), imp["raggio_metri"])

COLORI_STATO = {"🔴": [200, 60, 50], "🟠": [224, 140, 30], "🟢": [40, 140, 90], "⚪": [110, 125, 138]}

def coordinate(testo):
    m = re.fullmatch(r"\s*(-?\d{1,2}\.\d+)\s*,\s*(-?\d{1,3}\.\d+)\s*", str(testo or ""))
    return (float(m[1]), float(m[2])) if m else None

# Le vecchie versioni registravano questa posizione finta per tutti
GPS_FINTO = (41.229565, 14.508582)

def coordinate_indirizzo(testo):
    """Coordinate scritte al posto dell'indirizzo: "41.10244 14.22443" oppure 41°52'18.7"N 12°44'21.5"E."""
    testo = str(testo or "").strip()
    if m := re.fullmatch(r"(\d{2}\.\d{4,})[\s,]+(\d{1,2}\.\d{4,})", testo):
        return float(m[1]), float(m[2])
    if m := re.fullmatch(r"""(\d+)°\s*(\d+)['’′]\s*([\d.]+)["”″]\s*N[\s,]+(\d+)°\s*(\d+)['’′]\s*([\d.]+)["”″]\s*E""", testo):
        g = [float(x) for x in m.groups()]
        return g[0] + g[1] / 60 + g[2] / 3600, g[3] + g[4] / 60 + g[5] / 3600
    return None

def posizioni_postazioni(luoghi):
    """Dove si trova ogni postazione: punto impostato, coordinate nell'indirizzo, oppure centro delle ultime entrate."""
    trovate = {l["id_postazione"]: (l["lat"], l["lon"]) for l in luoghi}
    for _, r in df_post.iterrows():
        if (id_p := r["id_postazione"]) in trovate:
            continue
        punto = coordinate_indirizzo(r.get("indirizzo_sede"))
        if not punto and not df_turni.empty:
            suoi = df_turni[df_turni["id_postazione"] == id_p].sort_values("data_dt", key=lambda c: c.map(str))
            entrate = [g for g in map(coordinate, suoi["gps_check_in"]) if g and g != GPS_FINTO][-20:]
            if entrate:
                punto = tuple(float(x) for x in pd.DataFrame(entrate).median())
        if punto:
            trovate[id_p] = punto
    return trovate

def punti_postazioni(luoghi):
    """Le postazioni da mettere sulla mappa e quelle di cui non si conosce la posizione, come (nome, ha turni)."""
    oggi = data_italiana()
    prossimi = df_turni[df_turni["data_dt"].apply(lambda d: isinstance(d, date) and oggi <= d <= oggi + timedelta(days=7)).astype(bool)].sort_values(["data_dt", "ora_inizio_prevista"])
    posizioni, punti, senza = posizioni_postazioni(luoghi), [], []
    for id_p in df_post["id_postazione"]:
        suoi, nome = prossimi[prossimi["id_postazione"] == id_p], nome_postazione_da_id(id_p)
        if id_p not in posizioni:
            senza.append((nome, not suoi.empty))
            continue
        righe = [f"{t['data_dt']:%d/%m} {t['ora_inizio_prevista']}-{t['ora_fine_prevista']} {t['cognome_guardia']}" for _, t in suoi.iterrows()]
        testo = "\n".join(righe[:4] + ([f"e altri {len(righe) - 4} turni"] if len(righe) > 4 else [])) or "Nessun turno nei prossimi 7 giorni"
        punti.append({"nome": nome, "id_postazione": id_p, "lat": posizioni[id_p][0], "lon": posizioni[id_p][1], "testo": testo, "con_turni": bool(righe),
                      "colore": [31, 78, 107] if righe else [165, 178, 188]})
    return punti, senza

def disegna_mappa(punti, vista, percorso=None, zone=None, chiave=None, postazioni=()):
    """Mappa che si sposta e si ingrandisce; passando su un punto compaiono i dettagli. Restituisce il punto cliccato."""
    strati = []
    if zone:
        strati.append(pdk.Layer("ScatterplotLayer", zone, id="zone", pickable=True, get_position=["lon", "lat"], get_radius="raggio", get_fill_color=[31, 78, 107, 40],
                                get_line_color=[31, 78, 107], stroked=True, line_width_min_pixels=1))
    if postazioni:
        strati.append(pdk.Layer("ScatterplotLayer", postazioni, id="postazioni", pickable=True, get_position=["lon", "lat"], get_fill_color="colore", get_radius=1,
                                radius_min_pixels=7, radius_max_pixels=7, get_line_color=[255, 255, 255], stroked=True, line_width_min_pixels=2))
        strati.append(pdk.Layer("TextLayer", [p for p in postazioni if p["con_turni"]], id="nomi_postazioni", pickable=True, get_position=["lon", "lat"], get_text="nome", get_size=12,
                                get_color=[31, 78, 107], get_pixel_offset=[0, 18], font_weight=600, font_family=pdk.types.String("Arial, sans-serif"), background=True,
                                get_background_color=[255, 255, 255, 220], background_padding=[4, 2], character_set=pdk.types.String("auto")))
    if percorso and len(percorso) > 1:
        strati.append(pdk.Layer("PathLayer", [{"path": percorso}], get_path="path", get_color=[31, 78, 107, 150], width_min_pixels=3))
    strati.append(pdk.Layer("ScatterplotLayer", punti, id="punti", get_position=["lon", "lat"], get_fill_color="colore", get_radius=1, radius_min_pixels=9 if not percorso else 5,
                            radius_max_pixels=9, get_line_color=[255, 255, 255], stroked=True, line_width_min_pixels=2, pickable=True))
    if not percorso:
        strati.append(pdk.Layer("TextLayer", punti, id="nomi", pickable=True, get_position=["lon", "lat"], get_text="nome", get_size=14, get_color=[23, 35, 45], get_pixel_offset=[0, -22],
                                font_weight=600, font_family=pdk.types.String("Arial, sans-serif"), background=True, get_background_color=[255, 255, 255, 220], background_padding=[5, 3], character_set=pdk.types.String("auto")))
    evento = st.pydeck_chart(pdk.Deck(layers=strati, initial_view_state=vista, map_style="light", tooltip={"text": "{nome}\n{testo}"}),
                             height=520, key=chiave, on_select="rerun", selection_mode="single-object")
    scelti = [o for oggetti in evento.selection.get("objects", {}).values() for o in oggetti]
    return scelti[0] if scelti else None

def turni_del_punto(scelto):
    """Sotto la mappa: i turni della postazione cliccata e quelli dell'operatore, da ieri ai prossimi 7 giorni."""
    oggi = data_italiana()
    vicini = df_turni[df_turni["data_dt"].apply(lambda d: isinstance(d, date) and oggi - timedelta(days=1) <= d <= oggi + timedelta(days=7)).astype(bool)]
    vicini = vicini.sort_values(["data_dt", "ora_inizio_prevista"]).assign(nome_cliente=lambda d: d["id_postazione"].map(nome_postazione_da_id))
    colonne = ["data", "ora_inizio_prevista", "ora_fine_prevista", "cognome_guardia", "nome_cliente", "check_in_effettivo", "check_out_effettivo"]
    with st.container(border=True):
        c1, c2 = st.columns([5, 1], vertical_alignment="center")
        c1.markdown(f"#### {nome_postazione_da_id(scelto['id_postazione'])}")
        if c2.button("Chiudi", key="mappa_chiudi", use_container_width=True):
            st.session_state["mappa_scelto"] = None
            st.rerun(scope="fragment")
        st.caption("Da ieri ai prossimi 7 giorni.")
        st.markdown("**Turni di questa postazione**")
        della_postazione = vicini[vicini["id_postazione"] == scelto["id_postazione"]]
        if della_postazione.empty:
            st.info("Nessun turno in questi giorni.")
        else:
            tabella(della_postazione, [c for c in colonne if c != "nome_cliente"])
        if scelto.get("id_guardia"):
            st.markdown(f"**Tutti i turni di {scelto['nome']}**")
            suoi = vicini[vicini["id_guardia"].astype(str).str.strip() == scelto["id_guardia"]]
            tabella(suoi, [c for c in colonne if c != "cognome_guardia"])

def inquadra(punti):
    vista = pdk.data_utils.compute_view(pd.DataFrame(punti)[["lon", "lat"]])
    return pdk.ViewState(latitude=vista.latitude, longitude=vista.longitude, zoom=min(vista.zoom - 0.5, 14) if len(punti) > 1 else 14)

@st.fragment(run_every=30)
def riquadro_in_servizio(imp):
    raggi = raggi_postazioni()
    adesso = ora_italiana()
    in_servizio = [t for t in turni_con_entrata() if not timbrato(t.get("check_out_effettivo")) and t["giorno"] >= data_italiana() - timedelta(days=1)]
    righe, punti = [], []
    for t in in_servizio:
        u = supabase.table("app_posizioni").select("quando,lat,lon,precisione,distanza,simulata").eq("id_turno", t["id_turno"]).order("quando", desc=True).limit(1).execute().data
        dist, punto = None, None
        if u:
            u = u[0]
            quando = pd.to_datetime(u["quando"], utc=True).tz_convert(FUSO_ITALIA)
            minuti, visto, dist, punto = (adesso - quando).total_seconds() / 60, f"{quando:%H:%M}", u["distanza"], (u["lat"], u["lon"])
            if minuti >= MINUTI_SEGNALE_ASSENTE:
                stato = f"🔴 Segnale assente da {int(minuti)} minuti"
            elif u["simulata"]:
                stato = "🔴 Posizione falsificata"
            elif dist is not None and dist - u["precisione"] > raggio_turno(t, imp, raggi):
                stato = "🟠 Lontano dalla postazione"
            else:
                stato = "🟢 In zona" if dist is not None else "⚪ Manca il punto della postazione"
        else:
            punto = coordinate(t.get("gps_check_in"))
            stato = "⚪ Posizione registrata all'entrata" if punto else "⚪ Nessuna posizione"
            visto = f"{t['entrata']:%H:%M}" if punto else "-"
        luogo = nome_postazione_da_id(t["id_postazione"])
        if punto:
            punti.append({"nome": t["cognome_guardia"], "id_guardia": str(t["id_guardia"]).strip(), "id_postazione": str(t["id_postazione"]).strip(), "lat": punto[0], "lon": punto[1], "colore": COLORI_STATO[stato[0]],
                          "testo": f"{luogo}\n{stato[2:]}\nPosizione delle {visto}"})
        righe.append({"Operatore": t["cognome_guardia"], "Postazione": luogo, "Entrata": f"{t['entrata']:%H:%M}",
                      "Stato": stato, "Posizione delle": visto, "Distanza (m)": dist})

    c1, c2, c3 = st.columns(3)
    c1.metric("In servizio adesso", len(righe), border=True)
    c2.metric("Sulla mappa", len(punti), border=True)
    c3.metric("Da controllare", sum(r["Stato"][0] in "🔴🟠" for r in righe), border=True)
    luoghi = supabase.table("app_luoghi").select("*").execute().data
    postazioni, senza = punti_postazioni(luoghi)
    if punti or postazioni:
        sx, dx = st.columns([2, 3], vertical_alignment="bottom")
        solo = dx.toggle("Mostra anche le postazioni senza turni nei prossimi 7 giorni", value=True, key="mappa_tutte")
        postazioni = [p for p in postazioni if p["con_turni"] or solo]
        nomi = {"Tutti": None} | {p["nome"]: [p] for p in sorted(punti, key=lambda p: p["nome"])}
        nomi |= {f"Postazione {p['nome']} ({p['id_postazione']})": [p] for p in sorted(postazioni, key=lambda p: p["nome"].lower())}
        if st.session_state.get("mappa_chi") not in nomi:
            st.session_state["mappa_chi"] = "Tutti"
        chi = sx.selectbox("Inquadra", list(nomi), key="mappa_chi")
        # L'inquadratura resta ferma tra un aggiornamento e l'altro, così non perdi lo zoom
        gruppo = (chi, solo, tuple(sorted(p["nome"] for p in punti)))
        if st.session_state.get("mappa_gruppo") != gruppo:
            st.session_state["mappa_gruppo"] = gruppo
            st.session_state["mappa_vista"] = inquadra(nomi[chi] or punti + postazioni)
        zone = [{"lat": l["lat"], "lon": l["lon"], "raggio": l["raggio_metri"] or imp["raggio_metri"],
                 "id_postazione": l["id_postazione"], "nome": nome_postazione_da_id(l["id_postazione"]), "testo": "Zona della postazione"} for l in luoghi]
        cliccato = disegna_mappa(punti, st.session_state["mappa_vista"], zone=zone, chiave="mappa_servizio", postazioni=postazioni)
        # Gli aggiornamenti automatici possono azzerare il clic: il riquadro resta aperto finché non se ne sceglie un altro o si chiude
        chi_e = cliccato and (cliccato["id_postazione"], cliccato.get("id_guardia"))
        if chi_e != st.session_state.get("mappa_clic"):
            st.session_state["mappa_clic"] = chi_e
            if cliccato:
                st.session_state["mappa_scelto"] = cliccato
        st.caption("**Postazioni** (punti piccoli): blu con turni nei prossimi 7 giorni, grigio chiaro senza turni. "
                   "**Operatori in servizio** (punti grandi): verde in zona, arancione lontano, rosso segnale assente o falsificato, grigio posizione registrata solo all'entrata. "
                   f"Aggiornata alle {adesso:%H:%M:%S}, si aggiorna da sola ogni 30 secondi.")
        if st.session_state.get("mappa_scelto"):
            turni_del_punto(st.session_state["mappa_scelto"])
        else:
            st.info("Clicca un operatore o una postazione sulla mappa per vedere i turni collegati.")
    urgenti, altre = [n for n, turni in senza if turni], [n for n, turni in senza if not turni]
    dove = "Aggiungi il punto in Impostazioni, Controllo posizione, Punti delle postazioni."
    if urgenti:
        st.warning(f"Con turni in programma ma senza posizione: {', '.join(urgenti)}. {dove}")
    if altre:
        with st.expander(f"Altre postazioni senza posizione ({len(altre)})"):
            st.write(", ".join(sorted(altre, key=str.lower)) + ". " + dove)
    if righe:
        st.dataframe(pd.DataFrame(righe), use_container_width=True, hide_index=True)
    else:
        st.info("Nessun operatore ha un turno aperto.")

def leggi_impostazioni_controllo():
    try:
        return supabase.table("app_impostazioni").select("*").eq("id", 1).execute().data[0]
    except Exception:
        st.info("Questa sezione si attiva quando l'app operatori viene collegata al database.")
        return None

def pagina_mappa():
    titolo("Mappa in tempo reale", "Tutte le postazioni con i loro turni e gli operatori in servizio.")
    imp = leggi_impostazioni_controllo()
    if imp is None:
        return
    tab_ora, tab_turno = st.tabs(["Adesso", "Percorso di un turno"])
    with tab_ora:
        if not imp["attivo"]:
            st.info("Il controllo durante il turno è spento: la mappa mostra la posizione registrata all'entrata. Per seguire gli spostamenti accendilo in Impostazioni, Controllo posizione.")
        riquadro_in_servizio(imp)

    with tab_turno:
        scelte = {f"{t['giorno']:%d/%m/%Y}, {nome_turno(t)} ({t['id_turno']})": t for t in turni_con_entrata()}
        scelta = st.selectbox("Turno (ultimi 30 giorni)", list(scelte), index=None, placeholder="Scegli un turno")
        if scelta:
            t = scelte[scelta]
            df = leggi_posizioni(t["id_turno"])
            raggio = raggio_turno(t, imp, raggi_postazioni())
            verifiche = supabase.table("app_controlli").select("*").eq("id_turno", t["id_turno"]).order("numero").execute().data
            fine = t["uscita"] or ora_italiana()
            c1, c2, c3 = st.columns(3)
            c1.metric("Entrata", f"{t['entrata']:%H:%M}", border=True)
            c2.metric("Uscita", f"{fine:%H:%M}" if t["uscita"] else "Non registrata", border=True)
            c3.metric("Posizioni ricevute", len(df), border=True)
            if df.empty and not verifiche:
                st.info("Per questo turno l'app non ha inviato posizioni.")
            else:
                if not df.empty:
                    punti = [{"nome": f"{r.quando:%H:%M}", "lat": r.lat, "lon": r.lon, "colore": COLORI_STATO["🟠" if fuori else "🟢"],
                              "testo": "Lontano dalla postazione" if fuori else "In zona"} for r, fuori in zip(df.itertuples(), fuori_zona(df, raggio))]
                    disegna_mappa(punti, inquadra(punti), percorso=df[["lon", "lat"]].values.tolist(), chiave="mappa_percorso")
                    st.caption("Verde in zona, arancione lontano dalla postazione. Passa su un punto per vedere l'ora.")
                eventi = eventi_turno(df, t["entrata"], fine, raggio, imp["minuti_controllo"], imp["minuti_risposta"], verifiche)
                if eventi:
                    st.dataframe(pd.DataFrame([{"Evento": e[1], "Quando": e[2]} for e in eventi]), use_container_width=True, hide_index=True)
                else:
                    st.success("Nessuna anomalia: segnale continuo e operatore sempre in zona.")
                colonne = st.columns(3)
                for i, v in enumerate(verifiche):
                    colonne[i % 3].image(v["foto"], caption=f"Verifica {v['numero']}", use_container_width=True)

def pagina_controllo(adm):
    titolo("Controllo posizione", "Accensione del controllo durante il turno e punti delle postazioni.")
    imp = leggi_impostazioni_controllo()
    if imp is None:
        return
    tab_imp, tab_luoghi = st.tabs(["Controllo", "Punti delle postazioni"])

    with tab_luoghi:
        st.write("Il punto della postazione serve a calcolare la distanza dell'operatore. Se manca, si usa la posizione registrata all'entrata.")
        luoghi = {l["id_postazione"]: l for l in supabase.table("app_luoghi").select("*").execute().data}
        nomi = {f"{r['nome_cliente']} ({r['id_postazione']})" + ("" if str(r["id_postazione"]).strip() in luoghi else ", punto da impostare"): str(r["id_postazione"]).strip() for _, r in df_post.iterrows()}
        scelta_l = st.selectbox("Postazione", list(nomi), key="luogo_sel") if nomi else None
        if scelta_l:
            id_l = nomi[scelta_l]
            att = luoghi.get(id_l)
            with st.form(f"form_luogo_{id_l}"):
                coord = st.text_input("Coordinate", value=f"{att['lat']}, {att['lon']}" if att else "", placeholder="41.123456, 14.123456",
                                      help="In Google Maps, dal computer: clic destro sul punto e clic sulle coordinate per copiarle.")
                raggio_l = st.number_input("Distanza massima per questa postazione (metri)", 0, 20000, (att or {}).get("raggio_metri") or 0, step=50,
                                           help=f"Lascia 0 per usare quella generale ({imp['raggio_metri']} metri). Aumentala per le aree grandi.")
                if st.form_submit_button("Salva il punto", type="primary"):
                    punto = coordinate(coord)
                    if not punto or abs(punto[0]) > 90 or abs(punto[1]) > 180:
                        st.error("Scrivi le coordinate così: 41.123456, 14.123456")
                    elif 0 < raggio_l < 50:
                        st.error("La distanza deve essere almeno 50 metri, oppure 0 per usare quella generale.")
                    else:
                        supabase.table("app_luoghi").upsert({"id_postazione": id_l, "lat": punto[0], "lon": punto[1], "raggio_metri": int(raggio_l) or None}).execute()
                        registra_log(adm["nome"], "PUNTO_POSTAZIONE", f"Punto di {id_l}: {coord.strip()}, distanza {raggio_l or 'generale'}")
                        st.rerun()
            if att:
                st.map(pd.DataFrame([{"lat": att["lat"], "lon": att["lon"]}]), size=att["raggio_metri"] or imp["raggio_metri"])

    with tab_imp:
        st.warning("La legge italiana (art. 4 dello Statuto dei Lavoratori) chiede un accordo sindacale o l'autorizzazione dell'Ispettorato del Lavoro prima di accendere il controllo, oltre all'informativa agli operatori.")
        with st.form("form_controllo"):
            attivo = st.toggle("Controllo della posizione durante il turno", value=imp["attivo"])
            conferma = st.checkbox("Confermo di avere l'accordo o l'autorizzazione e di aver consegnato l'informativa agli operatori", value=imp["attivo"])
            minuti = st.number_input("Una verifica con foto ogni (minuti)", 15, 720, imp["minuti_controllo"], step=15, help="Cambialo quando nessuno è in servizio: vale anche per i turni già iniziati.")
            risposta = st.number_input("Tempo per rispondere alla verifica (minuti)", 5, 240, imp["minuti_risposta"], step=5)
            raggio = st.number_input("Distanza massima dalla postazione (metri)", 50, 20000, imp["raggio_metri"], step=50)
            giorni = st.number_input("Conserva le posizioni per (giorni)", 1, 180, imp["giorni_conservazione"])
            if st.form_submit_button("Salva", type="primary"):
                if attivo and not conferma:
                    st.error("Per accendere il controllo serve la conferma qui sopra.")
                elif risposta > minuti:
                    st.error("Il tempo per rispondere non può superare l'intervallo tra una verifica e l'altra.")
                else:
                    supabase.table("app_impostazioni").update({"attivo": attivo, "minuti_controllo": int(minuti), "minuti_risposta": int(risposta), "raggio_metri": int(raggio), "giorni_conservazione": int(giorni)}).eq("id", 1).execute()
                    registra_log(adm["nome"], "IMPOSTAZIONI_CONTROLLO", f"attivo={attivo}, verifica ogni {minuti} min, risposta entro {risposta} min, raggio {raggio} m, conservazione {giorni} giorni")
                    st.rerun()

def turni_del_dipendente(id_guardia, cognome):
    if df_turni.empty:
        return df_turni.iloc[0:0].copy()
    maschera = (
        (df_turni['id_guardia'].astype(str).str.strip().str.lower() == str(id_guardia).strip().lower()) |
        (df_turni['cognome_guardia'].astype(str).str.strip().str.lower() == str(cognome).strip().lower())
    )
    return df_turni[maschera].copy()

def render_settimana_dipendente(turni_dip, data_rif, etichetta):
    inizio = data_rif - timedelta(days=data_rif.weekday())
    fine = inizio + timedelta(days=6)
    st.markdown(f"#### {etichetta} — Settimana dal {inizio.strftime('%d/%m/%Y')} al {fine.strftime('%d/%m/%Y')}")

    if turni_dip.empty:
        settimana = turni_dip
    else:
        maschera = turni_dip['data_dt'].apply(
            lambda d: d is not None and pd.notna(d) and inizio <= d <= fine
        ).astype(bool)
        settimana = turni_dip[maschera].copy()

    if settimana.empty:
        st.info("Nessun turno assegnato in questa settimana.")
        return

    settimana['Ore_Turno'] = settimana.apply(estrai_ore_t, axis=1)
    settimana['Nome_Postazione'] = settimana['id_postazione'].apply(nome_postazione_da_id)

    # Metriche riepilogo
    m1, m2, m3 = st.columns(3)
    m1.metric("Turni nella settimana", len(settimana), border=True)
    m2.metric("Ore complessive", round(settimana['Ore_Turno'].sum(), 2), border=True)
    m3.metric("Postazioni diverse", settimana['Nome_Postazione'].nunique(), border=True)

    # Matrice Postazione x Giorno
    st.markdown("##### Riepilogo: postazioni per giorno")
    colonne_giorni = []
    for i in range(7):
        g = inizio + timedelta(days=i)
        colonne_giorni.append((g, f"{GIORNI_BREVI[i]} {g.strftime('%d/%m')}"))

    postazioni_sett = sorted(settimana['Nome_Postazione'].unique())
    righe_matrice = []
    for nome_p in postazioni_sett:
        riga = {"Postazione": nome_p}
        for g, etichetta_g in colonne_giorni:
            t_gp = settimana[(settimana['data_dt'] == g) & (settimana['Nome_Postazione'] == nome_p)]
            if t_gp.empty:
                riga[etichetta_g] = "—"
            else:
                orari = [f"{t.get('ora_inizio_prevista', '-')}-{t.get('ora_fine_prevista', '-')}" for _, t in t_gp.sort_values(by='ora_inizio_prevista').iterrows()]
                riga[etichetta_g] = " / ".join(orari)
        righe_matrice.append(riga)
    st.dataframe(pd.DataFrame(righe_matrice), use_container_width=True, hide_index=True)

    # Dettaglio giorno per giorno
    st.markdown("##### Dettaglio giorno per giorno")
    righe_dett = []
    for i in range(7):
        g = inizio + timedelta(days=i)
        etichetta_g = f"{GIORNI_IT[i]} ({g.strftime('%d/%m')})"
        tg = settimana[settimana['data_dt'] == g]
        if tg.empty:
            righe_dett.append({
                "Giorno": etichetta_g, "Turno": "-", "Postazione": "Riposo",
                "Orario": "-", "Ore": "-", "Entrata": "-", "Uscita": "-"
            })
        else:
            for _, t in tg.sort_values(by='ora_inizio_prevista').iterrows():
                cin = t.get('check_in_effettivo', '')
                cout = t.get('check_out_effettivo', '')
                righe_dett.append({
                    "Giorno": etichetta_g,
                    "Turno": t.get('id_turno', ''),
                    "Postazione": t['Nome_Postazione'],
                    "Orario": f"{t.get('ora_inizio_prevista', '-')} - {t.get('ora_fine_prevista', '-')}",
                    "Ore": t['Ore_Turno'],
                    "Entrata": cin if timbrato(cin) else "Non timbrato",
                    "Uscita": cout if timbrato(cout) else "Non timbrato"
                })
    st.dataframe(pd.DataFrame(righe_dett), use_container_width=True, hide_index=True)

# --- GESTIONE TURNI ---
def scelte_postazioni():
    return {f"{r['nome_cliente']} ({r['id_postazione']})": r["id_postazione"]
            for _, r in df_post.sort_values("nome_cliente", key=lambda c: c.astype(str).str.lower()).iterrows()}

def scelte_operatori():
    return {f"{r['cognome']} {r.get('nome') or ''} ({r['id_guardia']})": r
            for _, r in df_dip.sort_values("cognome", key=lambda c: c.astype(str).str.lower()).iterrows()}

def settimana_postazioni(lunedi):
    """Una riga per postazione e una colonna per giorno, con chi è di turno."""
    giorni = [lunedi + timedelta(days=i) for i in range(7)]
    in_settimana = df_turni["data_dt"].isin(giorni)
    # Restano visibili anche le postazioni coperte solo la settimana prima: potrebbero essere scoperte per dimenticanza
    prima = df_turni["data_dt"].isin([g - timedelta(days=7) for g in giorni])
    turni = df_turni[in_settimana]
    righe = []
    for id_p in sorted(set(df_turni[in_settimana | prima]["id_postazione"]), key=lambda i: nome_postazione_da_id(i).lower()):
        riga = {"Postazione": nome_postazione_da_id(id_p)}
        for i, g in enumerate(giorni):
            del_giorno = turni[(turni["id_postazione"] == id_p) & (turni["data_dt"] == g)].sort_values("ora_inizio_prevista")
            riga[f"{GIORNI_BREVI[i]} {g:%d/%m}"] = "\n\n".join(f"{t['cognome_guardia']}  \n{t['ora_inizio_prevista']}‑{t['ora_fine_prevista']}" for _, t in del_giorno.iterrows())
        righe.append(riga)
    return turni, pd.DataFrame(righe)

def pagina_turni(adm):
    titolo("Gestione turni", "La settimana di tutte le postazioni, i nuovi turni e quelli da togliere.")
    tab_sett, tab_nuovo, tab_elimina = st.tabs(["Settimana", "Nuovo turno", "Elenco ed eliminazione"])

    with tab_sett:
        giorno = st.date_input("Settimana del giorno", value=data_italiana(), key="turni_settimana", format="DD/MM/YYYY", width=220)
        lunedi = giorno - timedelta(days=giorno.weekday())
        turni, griglia = settimana_postazioni(lunedi)
        if griglia.empty:
            st.info("Nessun turno in questa settimana.")
        else:
            c1, c2, c3 = st.columns(3)
            c1.metric("Turni", len(turni), border=True)
            c2.metric("Operatori impegnati", turni["cognome_guardia"].nunique(), border=True)
            c3.metric("Ore previste", f"{turni.apply(estrai_ore_t, axis=1).sum() if len(turni) else 0:.0f}", border=True)
            colonna_oggi = f"{GIORNI_BREVI[data_italiana().weekday()]} {data_italiana():%d/%m}"
            stile = griglia.style.map(lambda v: "background-color: #fdf3e1" if v == "" else "")
            if colonna_oggi in griglia.columns:
                stile = stile.set_properties(subset=[colonna_oggi], **{"font-weight": "600"})
            st.table(stile.hide(axis="index"))
            st.caption("Le caselle colorate sono giorni senza turni. Oggi è in grassetto.")

    with tab_nuovo:
        esito = st.session_state.pop("turno_salvato", None)
        if esito:
            st.success(esito)
        postazioni, operatori = scelte_postazioni(), scelte_operatori()
        if not postazioni or not operatori:
            st.info("Prima aggiungi almeno una postazione e un dipendente nelle Impostazioni.")
        else:
            with st.container(border=True):
                c1, c2 = st.columns(2)
                scelta_p = c1.selectbox("Postazione", list(postazioni), key="nuovo_post")
                scelta_o = c2.selectbox("Operatore", list(operatori), key="nuovo_op")
                c3, c4, c5 = st.columns(3)
                giorno_n = c3.date_input("Data del servizio", value=data_italiana(), key="nuovo_data", format="DD/MM/YYYY")
                inizio = c4.text_input("Ora di inizio", value="22:00", key="nuovo_inizio")
                fine = c5.text_input("Ora di fine", value="06:00", key="nuovo_fine")
                op = operatori[scelta_o]
                id_g, cognome = str(op["id_guardia"]).strip(), str(op["cognome"]).strip()
                da, al = assistente.normalizza_ora(inizio), assistente.normalizza_ora(fine)
                impegni = turni_del_dipendente(id_g, cognome)
                impegni = impegni[impegni["data_dt"] == giorno_n]
                confermato = True
                if not impegni.empty:
                    elenco = "; ".join(f"{nome_postazione_da_id(t['id_postazione'])} {t['ora_inizio_prevista']}-{t['ora_fine_prevista']}" for _, t in impegni.iterrows())
                    st.warning(f"{cognome} ha già un turno il {giorno_n:%d/%m/%Y}: {elenco}")
                    confermato = st.checkbox("Aggiungi comunque un secondo turno", key="nuovo_doppio")
                if not da or not al:
                    st.error("Scrivi gli orari così: 22:00")
                elif st.button("Salva il turno", type="primary", key="nuovo_salva", disabled=not confermato):
                    nuovo = {"id_turno": f"T{int(time.time() * 1000)}", "data": f"{giorno_n:%d/%m/%Y}", "id_guardia": id_g, "cognome_guardia": cognome,
                             "id_postazione": postazioni[scelta_p], "ora_inizio_prevista": da, "ora_fine_prevista": al, "registrato_da": adm["nome"]}
                    try:
                        supabase.table("turni").insert(nuovo).execute()
                    except Exception as e:
                        st.error(f"Turno non salvato: {e}")
                    else:
                        registra_log(adm["nome"], "CREAZIONE_TURNO", f"Creato turno {nuovo['id_turno']} per {cognome} in data {nuovo['data']}" + (" [FORZATO]" if len(impegni) else ""))
                        st.session_state["turno_salvato"] = f"Salvato: {cognome}, {giorno_n:%d/%m/%Y} {da}-{al}, {scelta_p}."
                        st.session_state.pop("nuovo_doppio", None)
                        st.rerun()

    with tab_elimina:
        eliminati = st.session_state.pop("turni_eliminati", 0)
        if eliminati:
            st.success(f"Turni eliminati: {eliminati}.")
        c1, c2 = st.columns([2, 1], vertical_alignment="bottom")
        postazioni = scelte_postazioni()
        scelta_e = c1.selectbox("Postazione", list(postazioni), key="elimina_post") if postazioni else None
        passati = c2.toggle("Mostra anche i turni passati", key="elimina_passati")
        elenco = df_turni[df_turni["id_postazione"] == postazioni.get(scelta_e)]
        if not passati:
            elenco = elenco[elenco["data_dt"].apply(lambda d: isinstance(d, date) and d >= data_italiana()).astype(bool)]
        elenco = elenco.sort_values("data_dt", ascending=not passati, na_position="last")
        if elenco.empty:
            st.info("Nessun turno da mostrare per questa postazione.")
        else:
            vista = elenco[["id_turno", "data", "cognome_guardia", "ora_inizio_prevista", "ora_fine_prevista", "check_in_effettivo", "check_out_effettivo"]].fillna("").rename(columns=COLONNE)
            vista.insert(0, "Elimina", False)
            scelti = st.data_editor(vista, use_container_width=True, hide_index=True, disabled=[c for c in vista.columns if c != "Elimina"],
                                    key=f"elimina_tabella_{postazioni[scelta_e]}_{passati}_{len(elenco)}")
            ids = scelti[scelti["Elimina"]]["Turno"].tolist()
            sicuro = st.checkbox(f"Confermo: elimina per sempre i turni spuntati ({len(ids)})", key="elimina_conferma", disabled=not ids)
            if st.button("Elimina i turni spuntati", disabled=not (ids and sicuro), key="elimina_salva"):
                for tid in ids:
                    supabase.table("turni").delete().eq("id_turno", tid).execute()
                registra_log(adm["nome"], "CANCELLAZIONE_TURNI", f"Eliminati turni da {scelta_e}: {ids}")
                st.session_state["turni_eliminati"] = len(ids)
                st.session_state.pop("elimina_conferma", None)
                st.rerun()

# --- ASSISTENTE TURNI (chat laterale: foto, testo e voce letti da Claude) ---
NOMI_OPERAZIONE = {"crea": "Nuovo turno", "modifica": "Modifica", "elimina": "Elimina"}
TIPI_AUDIO = ["ogg", "opus", "mp3", "m4a", "wav", "aac"]

def turni_per_assistente():
    """Turni dalla settimana scorsa in poi, con i valori come sono scritti nel database."""
    da = data_italiana() - timedelta(days=7)
    recenti = df_turni[df_turni["data_dt"].apply(lambda d: isinstance(d, date) and d >= da).astype(bool)]
    return recenti.astype(object).where(recenti.notna(), None).to_dict("records")

def mostra_turno(t):
    return f"{t['cognome_guardia']}, {t['data'][:5]}, {t['ora_inizio_prevista']}-{t['ora_fine_prevista']}, {nome_postazione_da_id(t['id_postazione'])}"

def messaggio_iniziale():
    """Cosa c'è da sistemare nei prossimi giorni. Lo calcola il gestionale, senza usare Claude."""
    mancanti = assistente.turni_da_controllare(turni_per_assistente(), df_post.to_dict("records"), data_italiana())
    if not mancanti:
        return "Da oggi a dopodomani non vedo postazioni scoperte rispetto alla settimana scorsa."
    righe = [f"- **{GIORNI_BREVI[g.weekday()]} {g:%d/%m}, {nome}**: {motivo}" for g, nome, motivo in mancanti]
    return "Turni che potrebbero mancare, confrontando con la settimana scorsa:\n" + "\n".join(righe)

def rispondi_in_chat(testo, foto, vocale, chiave, chiave_voce):
    """Manda il messaggio a Claude e aggiunge la risposta alla conversazione."""
    chat = st.session_state["ass_chat"]
    if vocale:
        trascritto = assistente.trascrivi(vocale.getvalue(), vocale.name, chiave_voce)
        chat[-1]["testo"] = f"{testo}\n\n{trascritto}".strip()
        testo = f"{testo}\n\nVocale trascritto: {trascritto}"
    storia = st.session_state["ass_storia"]
    if storia:
        contenuto = assistente.contenuto_richiesta(testo, foto)
    else:
        contenuto = assistente.costruisci_messaggio(data_italiana(), df_dip.to_dict("records"), df_post.to_dict("records"),
                                                    turni_per_assistente(), testo, foto)
    proposta = assistente.chiedi_a_claude(chiave, contenuto, storia)
    storia += [{"role": "user", "content": contenuto}, {"role": "assistant", "content": proposta.model_dump_json()}]
    st.session_state["ass_proposta"] = proposta
    st.session_state["ass_numero"] = st.session_state.get("ass_numero", 0) + 1
    chat.append({"chi": "assistant", "testo": "\n\n".join([proposta.riepilogo] + [f"**Da chiarire:** {d}" for d in proposta.dubbi])})

def nuova_conversazione():
    st.session_state["ass_chat"] = []
    st.session_state["ass_storia"] = []
    st.session_state.pop("ass_proposta", None)

def riquadro_proposta(adm):
    """Le modifiche proposte, da spuntare e confermare. Solo qui si scrive nel database."""
    proposta = st.session_state.get("ass_proposta")
    if proposta is None or not proposta.operazioni:
        return
    turni = turni_per_assistente()
    righe = assistente.controlla(proposta.operazioni, turni, df_dip.to_dict("records"), df_post.to_dict("records"), data_italiana())
    scelte = []
    for n, r in enumerate(righe):
        with st.container(border=True):
            if st.checkbox(f"**{NOMI_OPERAZIONE[r['tipo']]}**", value=not r["errori"] and not r["avvisi"], disabled=bool(r["errori"]),
                           key=f"ass_riga_{st.session_state['ass_numero']}_{n}"):
                scelte.append(r)
            if r["prima"]:
                st.markdown(f"{'Prima: ' if r['dopo'] else ''}{mostra_turno(r['prima'])}")
            if r["dopo"]:
                st.markdown(f"{'Dopo: ' if r['prima'] else ''}**{mostra_turno(r['dopo'])}**")
            for e in r["errori"]:
                st.error(f"Non si può salvare: {e}")
            for a in r["avvisi"]:
                st.warning(f"Controlla: {a}")
    # Ricontrolla le sole righe spuntate: togliendone una può nascere una sovrapposizione
    ricontrollo = [{**r, "avvisi": []} for r in scelte]
    assistente.aggiungi_sovrapposizioni(ricontrollo, turni, mappa_id_postazione)
    for prima, dopo in zip(scelte, ricontrollo):
        for avviso in dopo["avvisi"]:
            if avviso not in prima["avvisi"]:
                st.warning(f"Con questa scelta {dopo['dopo']['cognome_guardia']} risulta {avviso}")

    c_ok, c_no = st.columns([2, 1])
    if c_ok.button(f"Salva {len(scelte)} {'modifica' if len(scelte) == 1 else 'modifiche'}", type="primary", disabled=not scelte, use_container_width=True, key="ass_conferma"):
        fatte, non_fatte = assistente.applica(supabase, scelte, adm["nome"])
        for azione, dettagli in fatte:
            registra_log(adm["nome"], azione, dettagli)
        # I turni sono cambiati: la prossima richiesta riparte dagli elenchi aggiornati
        st.session_state["ass_storia"] = []
        st.session_state.pop("ass_proposta", None)
        esito = [f"Salvate {len(fatte)} modifiche."] if fatte else []
        st.session_state["ass_chat"].append({"chi": "assistant", "testo": "\n\n".join(esito + [f"**Non salvato.** {x}" for x in non_fatte])})
        st.rerun()
    if c_no.button("Scarta", use_container_width=True, key="ass_annulla"):
        st.session_state["ass_storia"] = []
        st.session_state.pop("ass_proposta", None)
        st.session_state["ass_chat"].append({"chi": "assistant", "testo": "Proposta scartata. Non ho salvato niente."})
        st.rerun(scope="fragment")

@st.fragment
def chat_assistente(adm):
    # Il riquadro si aggiorna da solo, senza ripassare dal controllo di inattività in cima al file
    if not st.session_state.get("autenticato") or time.time() - st.session_state["ultimo_accesso"] > TIMEOUT_MINUTI * 60:
        st.rerun()
    st.session_state["ultimo_accesso"] = time.time()
    chiave = str(st.secrets.get("ANTHROPIC_API_KEY", "")).strip()
    chiave_voce = str(st.secrets.get("ELEVENLABS_API_KEY", "")).strip()
    if "ass_chat" not in st.session_state:
        nuova_conversazione()
    with st.container(key="chat_assistente"):
        with st.popover("Assistente turni", icon=":material/forum:", type="primary"):
            c_t, c_n = st.columns([3, 1.4], vertical_alignment="center")
            c_t.markdown("**Assistente turni**")
            if c_n.button("Ricomincia", key="ass_nuova", use_container_width=True, disabled=not st.session_state["ass_chat"]):
                nuova_conversazione()
                st.rerun(scope="fragment")
            with st.container(height=430, border=False, key="ass_messaggi", autoscroll=True):
                with st.chat_message("assistant", avatar=":material/shield:"):
                    st.markdown(messaggio_iniziale())
                    if chiave:
                        st.markdown("Manda una foto del messaggio oppure scrivi cosa cambiare. Salvo solo quello che confermi.")
                for m in st.session_state["ass_chat"]:
                    with st.chat_message(m["chi"], avatar=":material/person:" if m["chi"] == "user" else ":material/shield:"):
                        for f in m.get("foto", []):
                            st.image(f, width=220)
                        st.markdown(m["testo"])
                riquadro_proposta(adm)
                attesa = st.empty()
            if not chiave:
                st.info("La lettura di foto e messaggi non è ancora attiva: manca ANTHROPIC_API_KEY nei Secrets di Streamlit.")
                return
            inviato = st.chat_input("Es. sabato Rossi fa 17-07 al Cantiere Nord", key="ass_input", accept_file="multiple",
                                    file_type=["jpg", "jpeg", "png", "webp"] + (TIPI_AUDIO if chiave_voce else []), accept_audio=bool(chiave_voce))
            if not inviato:
                return
            testo = inviato.text.strip()
            audio = [f for f in inviato.files if f.name.rsplit(".", 1)[-1].lower() in TIPI_AUDIO]
            foto = [f.getvalue() for f in inviato.files if f not in audio]
            vocale = (inviato.audio if chiave_voce else None) or (audio[0] if audio else None)
            chat = st.session_state["ass_chat"]
            chat.append({"chi": "user", "testo": testo or ("" if foto else "Messaggio vocale"), "foto": foto})
            if len(foto) > 5 or len(audio) > 1:
                chat.append({"chi": "assistant", "testo": "Mandami al massimo 5 foto e un vocale per volta."})
            else:
                try:
                    with attesa, st.spinner("Sto leggendo..."):
                        rispondi_in_chat(testo, foto, vocale, chiave, chiave_voce)
                except assistente.ErroreAssistente as e:
                    chat.append({"chi": "assistant", "testo": str(e)})
            st.rerun(scope="fragment")

# --- NOTIFICHE AI RESPONSABILI ---
VOCE_NOTIFICHE = "Notifiche responsabili"
PAGINA_AVVISI = "https://gufi-della-notte.netlify.app/avvisi.html"
LETTERE_CODICE = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

def pagina_notifiche(adm):
    titolo("Notifiche responsabili", "Avvisi sul telefono per ritardi, uscite anticipate e modifiche.")
    try:
        imp = supabase.table("app_avvisi_impostazioni").select("minuti_primo,minuti_secondo,minuti_anticipo").eq("id", 1).execute().data[0]
        telefoni = supabase.table("app_avvisi_iscritti").select("id,responsabile,tutto,creato").order("creato").execute().data
    except Exception:
        st.info("Le notifiche non sono ancora attive sul server.")
        return

    st.markdown("#### Collega un telefono")
    st.caption("Il codice vale 30 minuti, una volta sola, per il telefono di chi ha fatto l'accesso qui.")
    if st.button("Crea il codice per il mio telefono", type="primary", key="avvisi_codice"):
        codice = "".join(secrets.choice(LETTERE_CODICE) for _ in range(8))
        supabase.table("app_avvisi_codici").insert({
            "codice_hash": hashlib.sha256(codice.encode()).hexdigest(),
            "responsabile": adm["id"].title(),
            "scade": (ora_italiana() + timedelta(minutes=30)).isoformat()
        }).execute()
        registra_log(adm["nome"], "CODICE_NOTIFICHE", "Creato un codice per collegare un telefono alle notifiche")
        st.session_state["avvisi_codice_nuovo"] = (codice, time.time() + 1800)
    codice, scade = st.session_state.get("avvisi_codice_nuovo", ("", 0))
    if time.time() < scade:
        st.success(f"Codice: **{codice}**")
        st.markdown("Sul telefono apri questo link, senza mandarlo ad altri:")
        st.code(f"{PAGINA_AVVISI}#codice={codice}", language=None)

    st.markdown("#### Telefoni collegati")
    if not telefoni:
        st.info("Nessun telefono collegato: per ora gli avvisi non partono.")
    for t in telefoni:
        c1, c2 = st.columns([4, 1])
        creato = pd.to_datetime(t["creato"], utc=True).tz_convert(FUSO_ITALIA)
        c1.write(f"**{t['responsabile']}**, collegato il {creato:%d/%m/%Y alle %H:%M} — {'tutto subito' if t['tutto'] else 'urgenze e riepilogo'}")
        if c2.button("Scollega", key=f"avvisi_via_{t['id']}"):
            supabase.table("app_avvisi_iscritti").delete().eq("id", t["id"]).execute()
            registra_log(adm["nome"], "SCOLLEGA_NOTIFICHE", f"Scollegato il telefono di {t['responsabile']}")
            st.rerun()

    st.markdown("#### Quando avvisare")
    with st.form("form_avvisi"):
        c1, c2, c3 = st.columns(3)
        primo = c1.number_input("Entrata mancante, primo avviso (minuti)", 1, 240, imp["minuti_primo"])
        secondo = c2.number_input("Secondo avviso (minuti)", 2, 480, imp["minuti_secondo"])
        anticipo = c3.number_input("Uscita anticipata di almeno (minuti)", 5, 480, imp["minuti_anticipo"])
        if st.form_submit_button("Salva"):
            if secondo <= primo:
                st.error("Il secondo avviso deve arrivare dopo il primo.")
            else:
                supabase.table("app_avvisi_impostazioni").update({"minuti_primo": primo, "minuti_secondo": secondo, "minuti_anticipo": anticipo}).eq("id", 1).execute()
                registra_log(adm["nome"], "IMPOSTAZIONI_NOTIFICHE", f"primo {primo} min, secondo {secondo} min, uscita anticipata {anticipo} min")
                st.success("Salvato.")

    st.markdown("#### Ultimi avvisi")
    ultimi = supabase.table("app_avvisi").select("quando,titolo,testo").order("id", desc=True).limit(50).execute().data
    if ultimi:
        df = pd.DataFrame(ultimi)
        df["quando"] = pd.to_datetime(df["quando"], utc=True, format="ISO8601").dt.tz_convert(FUSO_ITALIA).dt.strftime("%d/%m/%Y %H:%M")
        st.dataframe(df.rename(columns={"quando": "Quando", "titolo": "Avviso", "testo": "Dettagli"}), use_container_width=True, hide_index=True)
    else:
        st.caption("Ancora nessun avviso.")

# -------------------------------------------------------------------------------------------------
# LOGIN
# -------------------------------------------------------------------------------------------------
if not st.session_state["autenticato"]:
    c1, c2, c3 = st.columns([1, 1.4, 1])
    with c2:
        c_logo, c_nome = st.columns([1, 4], vertical_alignment="center")
        c_logo.image("app/icone/icona-192.png", width=88)
        c_nome.markdown("## I Gufi della Notte\nGestione turni e servizi di vigilanza")
        tab_user, tab_admin = st.tabs(["Operatori", "Responsabili"])

        with tab_user:
            st.info("Accedi con il tuo Cognome e la tua Password personale.")
            with st.form("form_login_op"):
                cognome_input = st.text_input("Cognome")
                pwd_input = st.text_input("Password", type="password")
                btn_op = st.form_submit_button("Accedi", type="primary", use_container_width=True)
                if btn_op:
                    val_cognome = cognome_input.strip().lower()
                    val_pwd = pwd_input.strip()
                    trovato = df_dip[df_dip['cognome'].astype(str).str.strip().str.lower() == val_cognome]

                    if not trovato.empty:
                        # Con cognomi uguali entra chi ha la password corrispondente
                        record_dip = next((r for _, r in trovato.iterrows() if password_corretta(val_pwd, r.get('password'))), None)
                        if record_dip is not None:
                            if not password_cifrata(record_dip['password']):
                                supabase.table("dipendenti").update({"password": cifra_password(val_pwd)}).eq("id_guardia", record_dip['id_guardia']).execute()
                            st.session_state["autenticato"] = True
                            st.session_state["ruolo"] = "operatore"
                            st.session_state["utente_corrente"] = {
                                "id": str(record_dip['id_guardia']).strip(),
                                "cognome": record_dip['cognome'].strip(),
                                "nome": f"{record_dip.get('nome', '')} {record_dip.get('cognome', '')}".strip()
                            }
                            registra_log(st.session_state["utente_corrente"]["nome"], "LOGIN_DIPENDENTE", f"Accesso {record_dip['cognome']}")
                            st.rerun()
                        else:
                            st.error("Password errata.")
                    else:
                        st.error("Nessun dipendente trovato con questo cognome.")

        with tab_admin:
            with st.form("form_login_adm"):
                adm_user = st.selectbox("Utente", list(CREDENZIALI_ADMIN.keys()), format_func=lambda x: CREDENZIALI_ADMIN[x]["nome"])
                adm_pwd = st.text_input("Password", type="password")
                btn_adm = st.form_submit_button("Accedi", type="primary", use_container_width=True)
                if btn_adm:
                    pwd_admin = CREDENZIALI_ADMIN[adm_user]["password"]
                    if not pwd_admin:
                        st.error(f"Accesso non configurato: imposta ADMIN_PWD_{adm_user.upper()} nei Secrets di Streamlit.")
                    elif password_corretta(adm_pwd.strip(), pwd_admin):
                        st.session_state["autenticato"] = True
                        st.session_state["ruolo"] = "admin"
                        st.session_state["utente_corrente"] = {
                            "id": adm_user,
                            "nome": CREDENZIALI_ADMIN[adm_user]["nome"]
                        }
                        registra_log(CREDENZIALI_ADMIN[adm_user]["nome"], "LOGIN_ADMIN", "Accesso eseguito")
                        st.rerun()
                    else:
                        st.error("Password errata.")
    st.stop()

# -------------------------------------------------------------------------------------------------
# AREA DIPENDENTE
# -------------------------------------------------------------------------------------------------
if st.session_state["ruolo"] == "operatore":
    op = st.session_state["utente_corrente"]
    c_h1, c_h2 = st.columns([4, 1.2])
    with c_h1:
        st.markdown(f"### {op['nome']}")
        st.caption(f"Operatore {op['id']}")
    with c_h2:
        if st.button("Esci", use_container_width=True):
            registra_log(op["nome"], "LOGOUT", "Disconnessione dipendente")
            st.session_state["autenticato"] = False
            st.rerun()

    st.markdown("---")
    tab_attivi, tab_settimana_op, tab_storico, tab_foto_op = st.tabs([
        "Turni da svolgere",
        "La mia settimana",
        "Storico",
        "Le mie foto"
    ])

    turni_miei = turni_del_dipendente(op['id'], op['cognome'])

    oggi = data_italiana()
    limite_aperti_recenti = oggi - timedelta(days=1)

    def turno_completato(r):
        return timbrato(r.get('check_in_effettivo')) and timbrato(r.get('check_out_effettivo'))

    if turni_miei.empty:
        condizione_attivo = pd.Series([], dtype=bool)
    else:
        condizione_attivo = (
            (turni_miei['data_dt'].apply(lambda d: d is not None and pd.notna(d) and d >= limite_aperti_recenti).astype(bool)) &
            (~turni_miei.apply(turno_completato, axis=1))
        )

    # 1. SCHEDA TURNI ATTIVI
    with tab_attivi:
        turni_attivi = turni_miei[condizione_attivo].copy() if not turni_miei.empty else turni_miei.copy()

        if not turni_attivi.empty:
            turni_attivi = turni_attivi.sort_values(
                by=['data_dt', 'ora_inizio_prevista', 'id_turno'],
                ascending=[True, True, True]
            )

        if turni_attivi.empty:
            st.success("Non ci sono turni da completare! Tutti i turni svolti sono stati archiviati regolarmente nello Storico.")
        else:
            giorno_precedente = None
            gps_attuale, gps_scaduta = rileva_gps()
            gps_ora = GPS_ASSENTE if gps_scaduta else gps_attuale

            for _, t in turni_attivi.iterrows():
                d_attuale = t.get('data_dt')

                if d_attuale != giorno_precedente:
                    giorno_precedente = d_attuale
                    if pd.notna(d_attuale):
                        nome_g = GIORNI_IT[d_attuale.weekday()]
                        d_label = f"{nome_g} {d_attuale.strftime('%d/%m/%Y')}"
                        if d_attuale == oggi:
                            d_label += " (OGGI)"
                    else:
                        d_label = "Data Non Riconosciuta"
                    st.markdown(f"### Turni di {d_label}")
                    st.markdown("---")

                id_t = str(t['id_turno']).strip()
                id_p = str(t.get('id_postazione', '')).strip()
                d_mostrata = t.get('data', 'Data N/D')
                data_oggettiva = d_attuale if pd.notna(d_attuale) else data_italiana()
                ora_ini = t.get('ora_inizio_prevista', '-')
                ora_fin = t.get('ora_fine_prevista', '-')
                c_in = t.get('check_in_effettivo', '')
                c_out = t.get('check_out_effettivo', '')

                p_info = df_post[df_post['id_postazione'] == id_p]
                nome_posto = p_info.iloc[0]['nome_cliente'] if not p_info.empty else id_p
                indirizzo_posto = str(p_info.iloc[0]['indirizzo_sede']).strip() if not p_info.empty else ""

                url_maps = f"https://www.google.com/maps/search/?api=1&query={urllib.parse.quote(indirizzo_posto if indirizzo_posto else nome_posto)}"

                with st.container():
                    st.markdown(f"#### {nome_posto} — turno {id_t}")
                    c_inf1, c_inf2 = st.columns([3, 1.5])
                    with c_inf1:
                        st.write(f"**Data:** {d_mostrata} | **Orario:** {ora_ini} - {ora_fin}")
                        st.write(f"**Indirizzo:** {indirizzo_posto if indirizzo_posto else 'Non specificato'}")
                        st.link_button("Apri Navigatore Google Maps", url_maps)
                    with c_inf2:
                        st.write(f"**Check-in:** {f'{c_in}' if timbrato(c_in) else 'Da effettuare'}")
                        st.write(f"**Check-out:** {f'{c_out}' if timbrato(c_out) else 'Da effettuare'}")

                    gia_fatto_in = timbrato(c_in)
                    gia_fatto_out = timbrato(c_out)

                    with st.expander(f"Timbra Servizio, Carica Foto o Aggiungi Foto Extra - Turno {id_t}"):
                        tab_in, tab_out, tab_extra = st.tabs([
                            "Check-in (Entrata)",
                            "Check-out (Uscita)",
                            "Aggiungi Foto Extra"
                        ])

                        with tab_in:
                            if gia_fatto_in:
                                st.success(f"Check-in già registrato in data {c_in}.")
                                st.button("Check-in già eseguito", disabled=True, key=f"btn_dis_in_{id_t}", use_container_width=True)
                            else:
                                with st.form(f"form_in_{id_t}"):
                                    st.caption(f"Posizione che verrà registrata: {gps_ora}")
                                    foto_in = st.file_uploader("Foto Entrata Postazione:", type=["jpg", "jpeg", "png"], key=f"fin_{id_t}")

                                    if st.form_submit_button("Conferma Check-in", type="primary", use_container_width=True):
                                        ad_str = ora_italiana().strftime("%d/%m/%Y %H:%M:%S")
                                        update_data = {
                                            "check_in_effettivo": ad_str,
                                            "gps_check_in": gps_ora,
                                            "registrato_da": f"{op['nome']} (Check-in)"
                                        }
                                        if foto_in:
                                            foto_url = salva_foto_su_storage(foto_in, data_oggettiva, nome_posto, op['id'], op['nome'], id_t, "IN", gps_ora)
                                            update_data["foto_postazione"] = foto_url

                                        supabase.table("turni").update(update_data).eq("id_turno", id_t).execute()
                                        registra_log(op["nome"], "TIMBRATURA_CHECKIN", f"Turno {id_t} - {nome_posto}")
                                        st.success("Check-in registrato con successo!")
                                        st.rerun()

                        with tab_out:
                            if gia_fatto_out:
                                st.success(f"Check-out già registrato in data {c_out}.")
                                st.button("Check-out già eseguito", disabled=True, key=f"btn_dis_out_{id_t}", use_container_width=True)
                            else:
                                with st.form(f"form_out_{id_t}"):
                                    st.caption(f"Posizione che verrà registrata: {gps_ora}")
                                    foto_out = st.file_uploader("Foto Uscita / Consegna:", type=["jpg", "jpeg", "png"], key=f"fout_{id_t}")

                                    if st.form_submit_button("Conferma Check-out", type="primary", use_container_width=True):
                                        ad_str = ora_italiana().strftime("%d/%m/%Y %H:%M:%S")
                                        update_data = {
                                            "check_out_effettivo": ad_str,
                                            "gps_check_out": gps_ora,
                                            "registrato_da": f"{op['nome']} (Check-out)"
                                        }
                                        if foto_out:
                                            foto_url = salva_foto_su_storage(foto_out, data_oggettiva, nome_posto, op['id'], op['nome'], id_t, "OUT", gps_ora)
                                            update_data["foto_postazione"] = foto_url

                                        supabase.table("turni").update(update_data).eq("id_turno", id_t).execute()
                                        registra_log(op["nome"], "TIMBRATURA_CHECKOUT", f"Turno {id_t} - {nome_posto}")
                                        st.success("Check-out completato con successo!")
                                        st.rerun()

                        with tab_extra:
                            st.info("Carica ulteriori foto extra per questo turno nella tua cartella.")
                            with st.form(f"form_extra_{id_t}"):
                                foto_extra = st.file_uploader("Seleziona Foto Extra:", type=["jpg", "jpeg", "png"], key=f"fextra_{id_t}")
                                desc_extra = st.text_input("Nota / Dettaglio foto (opzionale):", value="Controllo_Extra")

                                if st.form_submit_button("Carica foto extra", type="primary", use_container_width=True):
                                    if foto_extra:
                                        salva_foto_su_storage(foto_extra, data_oggettiva, nome_posto, op['id'], op['nome'], f"{id_t}_{pulisci_nome(desc_extra)}", "EXTRA", gps_ora)
                                        registra_log(op["nome"], "CARICAMENTO_FOTO_EXTRA", f"Turno {id_t} - {nome_posto}")
                                        st.success("Foto extra caricata correttamente!")
                                    else:
                                        st.error("Seleziona prima un'immagine.")

                    st.markdown("---")

    # 2. LA MIA SETTIMANA
    with tab_settimana_op:
        st.subheader("Le Mie Postazioni della Settimana")
        data_rif_op = st.date_input("Settimana del giorno", value=data_italiana(), key="dt_ref_op_sett", format="DD/MM/YYYY")
        render_settimana_dipendente(turni_miei, data_rif_op, f"{op['nome']}")

    # 3. SCHEDA STORICO COMPLETO PASSATI
    with tab_storico:
        st.subheader("Storico Completo dei Tuoi Turni")
        if turni_miei.empty:
            turni_passati = turni_miei.copy()
        else:
            turni_passati = turni_miei[~condizione_attivo].copy()
            turni_passati = turni_passati.sort_values(by='data_dt', ascending=False)

        if not turni_passati.empty:
            recap_storico = []
            for _, r_s in turni_passati.iterrows():
                id_p_s = str(r_s.get('id_postazione', '')).strip()
                p_r = df_post[df_post['id_postazione'] == id_p_s]
                nome_p_s = p_r.iloc[0]['nome_cliente'] if not p_r.empty else id_p_s

                recap_storico.append({
                    "Turno": r_s.get('id_turno', ''),
                    "Data": r_s.get('data', ''),
                    "Mese": r_s.get('Mese_Anno', ''),
                    "Postazione": nome_p_s,
                    "Orario": f"{r_s.get('ora_inizio_prevista', '-')} - {r_s.get('ora_fine_prevista', '-')}",
                    "Entrata": r_s.get('check_in_effettivo', '-'),
                    "Uscita": r_s.get('check_out_effettivo', '-')
                })

            df_st_view = pd.DataFrame(recap_storico)
            mesi_storico = ["Tutti i mesi"] + sorted([m for m in df_st_view['Mese'].dropna().unique() if m != 'Non riconosciuto'], reverse=True)
            scelta_m_op = st.selectbox("Mese", mesi_storico, key="filtro_storico_op")

            if scelta_m_op != "Tutti i mesi":
                df_st_view = df_st_view[df_st_view['Mese'] == scelta_m_op]

            st.dataframe(df_st_view, use_container_width=True, hide_index=True)
        else:
            st.info("Nessun turno archiviato nello storico.")

    # 4. SCHEDA FOTO CARICATE
    with tab_foto_op:
        st.subheader(f"Foto caricate da te ({op['nome']})")
        if turni_miei.empty:
            mie_foto = turni_miei
        else:
            mie_foto = turni_miei[
                (turni_miei['foto_postazione'].notna()) &
                (turni_miei['foto_postazione'].astype(str).apply(foto_disponibile))
            ]
        if not mie_foto.empty:
            cols = st.columns(3)
            for idx_f, (_, r_f) in enumerate(mie_foto.iterrows()):
                with cols[idx_f % 3]:
                    try:
                        st.image(r_f['foto_postazione'], caption=f"Turno: {r_f['id_turno']} ({r_f['data']})", use_container_width=True)
                    except Exception:
                        pass
        else:
            st.info("Nessuna foto da mostrare.")

    st.stop()

# -------------------------------------------------------------------------------------------------
# AREA ADMIN (TIZIANA & RINO)
# -------------------------------------------------------------------------------------------------
if st.session_state["ruolo"] == "admin":
    adm = st.session_state["utente_corrente"]
    chat_assistente(adm)
    st.logo("app/icone/logo.png", size="large")
    menu_admin = st.sidebar.radio("Sezione", list(SEZIONI), format_func=con_icona(SEZIONI), label_visibility="collapsed")
    st.sidebar.divider()
    st.sidebar.caption(adm["nome"])
    if st.sidebar.button("Esci", icon=":material/logout:", use_container_width=True):
        registra_log(adm["nome"], "LOGOUT", "Disconnessione admin")
        st.session_state["autenticato"] = False
        st.rerun()

    if menu_admin == VOCE_IMPOSTAZIONI:
        st.markdown("**Impostazioni**")
        menu_admin = st.segmented_control("Impostazioni", list(SEZIONI_IMPOSTAZIONI), default="Dipendenti", required=True,
                                          format_func=con_icona(SEZIONI_IMPOSTAZIONI), label_visibility="collapsed", key="menu_impostazioni")

    if menu_admin == "Gestione turni":
        pagina_turni(adm)

    elif menu_admin == VOCE_NOTIFICHE:
        pagina_notifiche(adm)

    elif menu_admin == "Mappa in tempo reale":
        pagina_mappa()

    elif menu_admin == "Controllo posizione":
        pagina_controllo(adm)

    # 1. VISTA POSTAZIONE SETTIMANALE
    elif menu_admin == "Copertura postazioni":
        titolo("Copertura postazioni", "Turni e timbrature di una postazione, giorno per giorno.")

        c_sel_p, c_sel_d = st.columns([2.5, 1.5])
        with c_sel_p:
            map_p = {f"{r['id_postazione']} - {r['nome_cliente']}": str(r['id_postazione']).strip() for _, r in df_post.iterrows()} if not df_post.empty else {}
            scelta_p_str = st.selectbox("Postazione", list(map_p.keys())) if map_p else None
            id_p_selezionato = map_p[scelta_p_str] if scelta_p_str else None

        with c_sel_d:
            data_riferimento = st.date_input("Settimana del giorno", value=data_italiana(), key="dt_ref_post", format="DD/MM/YYYY")

        if id_p_selezionato:
            inizio_sett = data_riferimento - timedelta(days=data_riferimento.weekday())
            fine_sett = inizio_sett + timedelta(days=6)
            st.markdown(f"#### Settimana dal {inizio_sett.strftime('%d/%m/%Y')} al {fine_sett.strftime('%d/%m/%Y')}")

            turni_post = df_turni[df_turni['id_postazione'] == id_p_selezionato].copy()
            righe_sett = []

            for i in range(7):
                g_curr = inizio_sett + timedelta(days=i)
                tg = turni_post[turni_post['data_dt'] == g_curr]

                if not tg.empty:
                    tg = tg.sort_values(by='ora_inizio_prevista', ascending=True)
                    for _, t in tg.iterrows():
                        cin = t.get('check_in_effettivo', '')
                        cout = t.get('check_out_effettivo', '')
                        righe_sett.append({
                            "Giorno": f"{GIORNI_IT[i]} ({g_curr.strftime('%d/%m')})",
                            "Turno": t.get('id_turno', ''),
                            "Operatore": t.get('cognome_guardia', ''),
                            "Orario": f"{t.get('ora_inizio_prevista', '-')} - {t.get('ora_fine_prevista', '-')}",
                            "Entrata": cin if timbrato(cin) else "Non timbrato",
                            "Uscita": cout if timbrato(cout) else "Non timbrato",
                            "Registrato da": t.get('registrato_da', 'Sistema')
                        })
                else:
                    righe_sett.append({
                        "Giorno": f"{GIORNI_IT[i]} ({g_curr.strftime('%d/%m')})",
                        "Turno": "-", "Operatore": "Nessuna guardia", "Orario": "-",
                        "Entrata": "-", "Uscita": "-", "Registrato da": "-"
                    })
            st.dataframe(pd.DataFrame(righe_sett), use_container_width=True, hide_index=True)

    # 1-bis. POSIZIONI DIPENDENTE (SETTIMANA)  <-- NUOVA SEZIONE
    elif menu_admin == "Settimana del dipendente":
        st.subheader("Settimana del dipendente")
        st.caption("Scegli un dipendente e una settimana: vedrai in quali postazioni lavora ogni giorno, gli orari, le ore totali e le timbrature.")

        if df_dip.empty:
            st.info("Nessun dipendente presente in anagrafica.")
        else:
            df_dip_ord = df_dip.sort_values(by='cognome', key=lambda s: s.astype(str).str.lower())
            map_dip_sett = {
                f"{r['cognome']} {r.get('nome', '')} ({r['id_guardia']})": (str(r['id_guardia']).strip(), str(r['cognome']).strip())
                for _, r in df_dip_ord.iterrows()
            }

            c_dip, c_data = st.columns([2.5, 1.5])
            with c_dip:
                scelta_dip_sett = st.selectbox("Dipendente", list(map_dip_sett.keys()), key="sel_dip_sett")
            with c_data:
                data_rif_dip = st.date_input("Settimana del giorno", value=data_italiana(), key="dt_ref_dip_sett", format="DD/MM/YYYY")

            id_dip_sel, cogn_dip_sel = map_dip_sett[scelta_dip_sett]
            turni_dip_sel = turni_del_dipendente(id_dip_sel, cogn_dip_sel)
            render_settimana_dipendente(turni_dip_sel, data_rif_dip, scelta_dip_sett)

    # 3. RECAP GENERALE POSTAZIONI
    elif menu_admin == "Riepilogo turni":
        titolo("Riepilogo turni", "Tutti i turni del mese, da scaricare in Excel.")
        if not df_turni.empty:
            recap_df = df_turni.merge(df_post[['id_postazione', 'nome_cliente', 'indirizzo_sede']], on='id_postazione', how='left')
            tutti_i_mesi = ["Tutti i mesi"] + sorted([m for m in recap_df['Mese_Anno'].dropna().unique() if m != "Non riconosciuto"], reverse=True)
            scelta_m = st.selectbox("Mese", tutti_i_mesi, width=280)

            view_recap = recap_df if scelta_m == "Tutti i mesi" else recap_df[recap_df['Mese_Anno'] == scelta_m]
            colonne_show = ['id_turno', 'data', 'Mese_Anno', 'id_postazione', 'nome_cliente', 'indirizzo_sede', 'cognome_guardia', 'ora_inizio_prevista', 'ora_fine_prevista', 'check_in_effettivo', 'check_out_effettivo', 'registrato_da']
            colonne_show = [c for c in colonne_show if c in view_recap.columns]
            tabella(view_recap[colonne_show])

            st.download_button(
                "Scarica il file (CSV)",
                data=view_recap[colonne_show].to_csv(index=False).encode('utf-8'),
                file_name="recap_turni_supabase.csv",
                mime="text/csv"
            )

    # 4. GESTIONE DIPENDENTI
    elif menu_admin == "Dipendenti":
        titolo("Dipendenti", "Anagrafica degli operatori e password di accesso.")
        tab_elenco, tab_mod, tab_agg = st.tabs(["Elenco", "Modifica o cambia password", "Nuovo dipendente"])

        with tab_mod:
            if not df_dip.empty:
                opzioni_mod = {f"{r['cognome']} {r['nome']} ({r['id_guardia']})": str(r['id_guardia']).strip() for _, r in df_dip.iterrows()}
                scelta_guardia_mod = st.selectbox("Dipendente", list(opzioni_mod.keys()))
                id_g_mod = opzioni_mod[scelta_guardia_mod]
                riga_g = df_dip[df_dip['id_guardia'] == id_g_mod].iloc[0]

                with st.form(f"form_modifica_{id_g_mod}"):
                    cm1, cm2 = st.columns(2)
                    with cm1:
                        mod_cognome = st.text_input("Cognome (serve per accedere)", value=str(riga_g.get('cognome', '')))
                        mod_nome = st.text_input("Nome", value=str(riga_g.get('nome', '')))
                    with cm2:
                        mod_email = st.text_input("Email", value=str(riga_g.get('email', '')))
                        mod_pwd = st.text_input("Nuova password (vuoto per non cambiarla)", value="", type="password")

                    if st.form_submit_button("Salva modifiche", type="primary"):
                        dati_mod = {
                            "cognome": mod_cognome.strip(),
                            "nome": mod_nome.strip(),
                            "email": mod_email.strip()
                        }
                        if mod_pwd.strip():
                            dati_mod["password"] = cifra_password(mod_pwd.strip())
                        supabase.table("dipendenti").update(dati_mod).eq("id_guardia", id_g_mod).execute()
                        registra_log(adm["nome"], "MODIFICA_DIPENDENTE", f"Aggiornato {mod_cognome} ({id_g_mod})")
                        st.success("Dati aggiornati.")
                        st.rerun()

        with tab_agg:
            with st.form("form_nuovo_dipendente"):
                c_d1, c_d2 = st.columns(2)
                with c_d1:
                    nuovo_id_g = st.text_input("Codice", value=f"G0{len(df_dip)+1:02d}")
                    nuovo_cognome = st.text_input("Cognome (serve per accedere)")
                    nuovo_nome = st.text_input("Nome")
                with c_d2:
                    nuova_email = st.text_input("Email")
                    nuova_pwd = st.text_input("Password iniziale (almeno 6 caratteri)", type="password")

                if st.form_submit_button("Salva il dipendente", type="primary"):
                    if not nuovo_cognome.strip():
                        st.error("Il cognome è obbligatorio.")
                    elif len(nuova_pwd.strip()) < 6:
                        st.error("Scegli una password iniziale di almeno 6 caratteri.")
                    else:
                        supabase.table("dipendenti").insert({
                            "id_guardia": nuovo_id_g.strip(),
                            "cognome": nuovo_cognome.strip(),
                            "nome": nuovo_nome.strip(),
                            "email": nuova_email.strip(),
                            "password": cifra_password(nuova_pwd.strip())
                        }).execute()
                        registra_log(adm["nome"], "AGGIUNGI_DIPENDENTE", f"Creato {nuovo_cognome} ({nuovo_id_g})")
                        st.success(f"Dipendente {nuovo_cognome} registrato!")
                        st.rerun()

        with tab_elenco:
            tabella(df_dip.sort_values("cognome", key=lambda c: c.astype(str).str.lower()), ["id_guardia", "cognome", "nome", "email"])

    # 5. GESTIONE POSTAZIONI
    elif menu_admin == "Postazioni":
        titolo("Postazioni", "Clienti e sedi dove si svolge il servizio.")
        tab_elenco_p, tab_mod_p, tab_agg_p, tab_orfani = st.tabs(["Elenco", "Modifica o elimina", "Nuova postazione", "Turni da ricollegare"])

        with tab_mod_p:
            if not df_post.empty:
                df_post_sorted = df_post.sort_values(by='id_postazione', ascending=True)
                map_mod_p = {f"{r['id_postazione']} - {r['nome_cliente']}": str(r['id_postazione']).strip() for _, r in df_post_sorted.iterrows()}

                scelta_p_mod = st.selectbox("Postazione", list(map_mod_p.keys()))
                id_pst_sel = map_mod_p[scelta_p_mod]
                riga_post = df_post_sorted[df_post_sorted['id_postazione'] == id_pst_sel].iloc[0]

                with st.form(f"form_modifica_post_{id_pst_sel}"):
                    cp_m1, cp_m2 = st.columns(2)
                    with cp_m1:
                        mod_nome_post = st.text_input("Cliente o sede", value=str(riga_post.get('nome_cliente', '')))
                    with cp_m2:
                        mod_ind_post = st.text_input("Indirizzo completo (per Google Maps)", value=str(riga_post.get('indirizzo_sede', '')))

                    n_turni_collegati = int((df_turni['id_postazione'] == id_pst_sel).sum()) if 'id_postazione' in df_turni.columns else 0
                    conferma_elimina = False
                    if n_turni_collegati > 0:
                        st.warning(f"A questa postazione sono collegati {n_turni_collegati} turni. Eliminandola, i turni resteranno senza postazione.")
                        conferma_elimina = st.checkbox("Confermo di voler eliminare la postazione anche se ha turni collegati")

                    c_salva, c_elimina = st.columns([1, 1])
                    with c_salva:
                        btn_salva_p = st.form_submit_button("Salva modifiche", type="primary", use_container_width=True)
                    with c_elimina:
                        btn_elimina_p = st.form_submit_button("Elimina postazione", type="secondary", use_container_width=True)

                    if btn_salva_p:
                        supabase.table("postazioni").update({
                            "nome_cliente": mod_nome_post.strip(),
                            "indirizzo_sede": mod_ind_post.strip()
                        }).eq("id_postazione", id_pst_sel).execute()
                        registra_log(adm["nome"], "MODIFICA_POSTAZIONE", f"Aggiornata {mod_nome_post} ({id_pst_sel})")
                        st.success("Postazione aggiornata.")
                        st.rerun()

                    if btn_elimina_p and n_turni_collegati > 0 and not conferma_elimina:
                        st.error("Eliminazione bloccata: spunta la conferma oppure riassegna prima i turni a un'altra postazione.")
                    elif btn_elimina_p:
                        supabase.table("postazioni").delete().eq("id_postazione", id_pst_sel).execute()
                        registra_log(adm["nome"], "ELIMINAZIONE_POSTAZIONE", f"Eliminata postazione {id_pst_sel} - {riga_post.get('nome_cliente')}")
                        st.success(f"Postazione {id_pst_sel} eliminata con successo!")
                        st.rerun()

        with tab_agg_p:
            with st.form("form_nuova_postazione"):
                c_p1, c_p2 = st.columns(2)
                with c_p1:
                    nuovo_id_p = st.text_input("Codice postazione", value=f"P0{len(df_post)+1:02d}")
                    nuovo_nome_p = st.text_input("Cliente o sede")
                with c_p2:
                    nuovo_ind_p = st.text_input("Indirizzo completo (per Google Maps)")

                if st.form_submit_button("Salva la postazione", type="primary"):
                    if not nuovo_nome_p.strip():
                        st.error("Il nome del cliente è obbligatorio.")
                    else:
                        supabase.table("postazioni").insert({
                            "id_postazione": nuovo_id_p.strip(),
                            "nome_cliente": nuovo_nome_p.strip(),
                            "indirizzo_sede": nuovo_ind_p.strip()
                        }).execute()
                        registra_log(adm["nome"], "AGGIUNGI_POSTAZIONE", f"Creata {nuovo_nome_p} ({nuovo_id_p})")
                        st.success(f"Postazione {nuovo_nome_p} registrata!")
                        st.rerun()

        # --- RECUPERO TURNI SENZA POSTAZIONE (ID non più esistente) ---
        with tab_orfani:
            ids_validi = set(df_post['id_postazione']) if not df_post.empty else set()
            turni_orfani = df_turni[~df_turni['id_postazione'].isin(ids_validi)] if 'id_postazione' in df_turni.columns else df_turni.iloc[0:0]
            if turni_orfani.empty:
                st.success("Tutti i turni sono collegati a una postazione esistente.")
            else:
                st.warning(f"Ci sono {len(turni_orfani)} turni collegati a un ID postazione che non esiste più (es. postazione eliminata o ID cambiato). Puoi ricollegarli qui sotto.")
                for vecchio_id, gruppo in turni_orfani.groupby('id_postazione'):
                    etichetta_id = vecchio_id if vecchio_id else "(vuoto)"
                    with st.expander(f"ID non trovato: {etichetta_id} — {len(gruppo)} turni"):
                        tabella(gruppo, ['id_turno', 'data', 'cognome_guardia', 'ora_inizio_prevista', 'ora_fine_prevista'])
                        if not df_post.empty:
                            map_dest = {f"{r['id_postazione']} - {r['nome_cliente']}": r['id_postazione'] for _, r in df_post.iterrows()}
                            dest_str = st.selectbox("Ricollega questi turni alla postazione:", list(map_dest.keys()), key=f"dest_orf_{etichetta_id}")
                            if st.button("Ricollega turni", key=f"btn_orf_{etichetta_id}", type="primary"):
                                id_dest = map_dest[dest_str]
                                for tid in gruppo['id_turno'].tolist():
                                    supabase.table("turni").update({"id_postazione": id_dest}).eq("id_turno", tid).execute()
                                registra_log(adm["nome"], "RICOLLEGA_TURNI", f"Spostati {len(gruppo)} turni da '{etichetta_id}' a {id_dest}")
                                st.success(f"{len(gruppo)} turni ricollegati a {dest_str}!")
                                time.sleep(0.5)
                                st.rerun()
                        else:
                            st.info("Crea prima una postazione a cui ricollegare i turni.")

        with tab_elenco_p:
            tabella(df_post, ["id_postazione", "nome_cliente", "indirizzo_sede"])

    # 6. PIANO ECONOMICO
    elif menu_admin == "Piano economico":
        titolo("Piano economico", "Ore previste dai turni, per dipendente e per postazione.")
        tab_eco_fatturato, tab_eco_dettaglio = st.tabs([
            "Ore per dipendente",
            "Ore per postazione"
        ])

        with tab_eco_fatturato:
            if not df_turni.empty:
                df_calc = df_turni.copy()
                df_calc['Ore_Turno'] = df_calc.apply(estrai_ore_t, axis=1)

                mesi_validi = sorted([m for m in df_calc['Mese_Anno'].dropna().unique() if m != "Non riconosciuto"], reverse=True)
                mesi_validi = ["Tutti i mesi"] + mesi_validi if mesi_validi else ["Tutti i mesi"]

                mese_scelto_eco = st.selectbox("Mese", mesi_validi, width=280)

                df_calc_filtro = df_calc if mese_scelto_eco == "Tutti i mesi" else df_calc[df_calc['Mese_Anno'] == mese_scelto_eco]
                tot_dip_mese = df_calc_filtro.groupby(['cognome_guardia', 'Mese_Anno'])['Ore_Turno'].sum().reset_index()
                tot_dip_mese.columns = ['Operatore', 'Mese', 'Ore']
                tot_dip_mese['Ore'] = tot_dip_mese['Ore'].round(2)
                st.dataframe(tot_dip_mese.sort_values(by=['Mese', 'Operatore']), use_container_width=True, hide_index=True)

        with tab_eco_dettaglio:
            if not df_turni.empty:
                df_dett = df_turni.copy()
                df_dett['Ore_Turno'] = df_dett.apply(estrai_ore_t, axis=1)
                mesi_disp_tab = sorted([m for m in df_dett['Mese_Anno'].dropna().unique() if m != "Non riconosciuto"], reverse=True)
                map_pst = {f"{r['id_postazione']} - {r['nome_cliente']}": str(r['id_postazione']).strip() for _, r in df_post.iterrows()}

                cp1, cp2 = st.columns(2)
                with cp1:
                    mese_filtro = st.selectbox("Mese", mesi_disp_tab if mesi_disp_tab else ["09/2026"])
                with cp2:
                    post_filtro_str = st.selectbox("Postazione", list(map_pst.keys())) if map_pst else None
                    id_pst_filtro = map_pst[post_filtro_str] if post_filtro_str else None

                turni_filtrati = df_dett[
                    (df_dett['Mese_Anno'] == mese_filtro) &
                    (df_dett['id_postazione'] == id_pst_filtro)
                ].copy()

                if not turni_filtrati.empty:
                    ore_tot = round(turni_filtrati['Ore_Turno'].sum(), 2)
                    cm1, cm2, cm3 = st.columns(3)
                    cm1.metric("Ore totali", f"{ore_tot:g}", border=True)
                    cm2.metric("Turni", len(turni_filtrati), border=True)
                    cm3.metric("Operatori", turni_filtrati["cognome_guardia"].nunique(), border=True)

                    guardie_agg = turni_filtrati.groupby('cognome_guardia')['Ore_Turno'].agg(['count', 'sum']).reset_index()
                    guardie_agg.columns = ['Operatore', 'Turni', 'Ore']
                    guardie_agg['Ore'] = guardie_agg['Ore'].round(2)
                    st.dataframe(guardie_agg, use_container_width=True, hide_index=True)

                    tabella_exp = turni_filtrati[['id_turno', 'data', 'cognome_guardia', 'ora_inizio_prevista', 'ora_fine_prevista', 'check_in_effettivo', 'check_out_effettivo', 'Ore_Turno', 'registrato_da']]
                    tabella(tabella_exp)

                    st.download_button(
                        "Scarica il file (CSV)",
                        data=tabella_exp.to_csv(index=False).encode('utf-8'),
                        file_name=f"Report_Ore_{id_pst_filtro}_{mese_filtro.replace('/', '_')}.csv",
                        mime="text/csv"
                    )
                else:
                    st.info(f"Nessun turno registrato per questa postazione nel mese {mese_filtro}.")

    # 7. FOTO CLOUD (SUDDIVISE PER CARTELLA: OPERATORE > DATA > POSTAZIONE)
    elif menu_admin == "Archivio foto":
        titolo("Archivio foto", "Le foto scattate dagli operatori, per persona, giorno e postazione.")

        with st.expander("Spazio occupato e compressione"):
            st.caption("Le nuove foto vengono compresse automaticamente al caricamento. Qui puoi comprimere anche quelle già presenti: restano allo stesso posto e con lo stesso link, ma occupano molto meno spazio.")
            if st.button("Calcola spazio occupato", key="btn_calcola_spazio"):
                try:
                    st.session_state["elenco_foto_storage"] = elenca_tutte_le_foto()
                except Exception as e_sp:
                    st.error(f"Errore di lettura dello Storage: {e_sp}")
            elenco_foto = st.session_state.get("elenco_foto_storage")
            if elenco_foto is not None:
                foto_pesanti = [f for f in elenco_foto if f["size"] > SOGLIA_FOTO_PESANTE and f["path"].lower().endswith((".jpg", ".jpeg", ".png"))]
                mb_totali = sum(f["size"] for f in elenco_foto) / (1024 * 1024)
                cs1, cs2, cs3 = st.columns(3)
                cs1.metric("Foto totali", len(elenco_foto), border=True)
                cs2.metric("Spazio occupato", f"{mb_totali:.0f} MB", border=True)
                cs3.metric("Foto ancora da comprimere", len(foto_pesanti), border=True)
                if foto_pesanti:
                    n_lotto = st.number_input("Quante foto comprimere adesso:", min_value=1, max_value=len(foto_pesanti), value=min(200, len(foto_pesanti)), key="n_lotto_compressione")
                    if st.button("Comprimi foto", type="primary", key="btn_comprimi_foto"):
                        barra = st.progress(0.0)
                        liberati = 0
                        errori = 0
                        lotto = foto_pesanti[:int(n_lotto)]
                        for idx_c, f_c in enumerate(lotto):
                            try:
                                originale = supabase.storage.from_(BUCKET_FOTO).download(f_c["path"])
                                compressa = comprimi_foto(originale)
                                if len(compressa) < len(originale):
                                    supabase.storage.from_(BUCKET_FOTO).update(
                                        path=f_c["path"],
                                        file=compressa,
                                        file_options={"content-type": "image/jpeg"}
                                    )
                                    liberati += len(originale) - len(compressa)
                                    f_c["size"] = len(compressa)
                                else:
                                    f_c["size"] = 0
                            except Exception:
                                errori += 1
                            barra.progress((idx_c + 1) / len(lotto))
                        registra_log(adm["nome"], "COMPRESSIONE_FOTO_CLOUD", f"Compresse {len(lotto) - errori} foto, liberati {liberati / (1024 * 1024):.0f} MB")
                        st.success(f"Compresse {len(lotto) - errori} foto: liberati {liberati / (1024 * 1024):.0f} MB." + (f" {errori} non riuscite." if errori else ""))
                        time.sleep(1.5)
                        st.rerun()
                else:
                    st.success("Tutte le foto sono già compresse.")

        try:
            root_items = lista_storage()
            operatori_cartelle = [item["name"] for item in root_items if "." not in item["name"]]

            if operatori_cartelle:
                cf1, cf2, cf3 = st.columns(3)
                op_scelto = cf1.selectbox("Operatore", sorted(operatori_cartelle), format_func=lambda n: n.replace("_", " "))

                if op_scelto:
                    date_items = lista_storage(op_scelto)
                    date_cartelle = [item["name"] for item in date_items if "." not in item["name"]]

                    if date_cartelle:
                        data_scelta = cf2.selectbox("Data", sorted(date_cartelle, reverse=True), format_func=lambda g: "/".join(reversed(g.split("-"))))

                        if data_scelta:
                            path_pos = f"{op_scelto}/{data_scelta}"
                            pos_items = lista_storage(path_pos)
                            pos_cartelle = [item["name"] for item in pos_items if "." not in item["name"]]

                            if pos_cartelle:
                                pos_scelta = cf3.selectbox("Postazione", sorted(pos_cartelle), format_func=lambda n: n.replace("_", " "))

                                if pos_scelta:
                                    path_file_finali = f"{op_scelto}/{data_scelta}/{pos_scelta}"
                                    file_items = lista_storage(path_file_finali)

                                    immagini_trovate = [item for item in file_items if item.get("name") and "." in item.get("name")]

                                    if immagini_trovate:
                                        st.caption(f"Foto trovate: {len(immagini_trovate)}. Spunta quelle da eliminare per sempre.")

                                        with st.form("form_elimina_foto_gerarchico"):
                                            paths_selezionati = []
                                            cols = st.columns(3)

                                            for idx_f, f_item in enumerate(immagini_trovate):
                                                nome_f = f_item["name"]
                                                f_path_rel = f"{path_file_finali}/{nome_f}"
                                                url_pub = supabase.storage.from_(BUCKET_FOTO).get_public_url(f_path_rel)

                                                with cols[idx_f % 3]:
                                                    st.image(url_pub, caption=f"{nome_f.replace('.jpg', '').replace('_', ' ')}", use_container_width=True)
                                                    if st.checkbox("Da eliminare", key=f"chk_ger_{idx_f}_{nome_f}"):
                                                        paths_selezionati.append(f_path_rel)

                                            st.markdown("---")
                                            btn_del_ger = st.form_submit_button("Elimina le foto spuntate", type="primary", use_container_width=True)

                                            if btn_del_ger:
                                                if paths_selezionati:
                                                    try:
                                                        supabase.storage.from_(BUCKET_FOTO).remove(paths_selezionati)
                                                        registra_log(adm["nome"], "CANCELLAZIONE_FOTO_CLOUD", f"Eliminate {len(paths_selezionati)} foto dal percorso {path_file_finali}")
                                                        st.success(f"{len(paths_selezionati)} foto eliminate.")
                                                        time.sleep(1)
                                                        st.rerun()
                                                    except Exception as e_del:
                                                        st.error(f"Errore durante l'eliminazione: {e_del}")
                                                else:
                                                    st.warning("Seleziona almeno una foto spuntando la casella.")
                                    else:
                                        st.info("Nessuna foto presente in questa cartella postazione.")
                            else:
                                st.info("Nessuna postazione trovata per questa data.")
                    else:
                        st.info("Nessuna data registrata per questo operatore.")
            else:
                st.info("Nessuna foto in archivio.")
        except Exception as e_err:
            st.error(f"Errore di lettura dalle cartelle Storage: {e_err}")

    # 8. PULIZIA OPERATORI & POSTAZIONI SENZA TURNI
    elif menu_admin == "Pulizia archivio":
        titolo("Pulizia archivio", "Operatori e postazioni senza nessun turno. Togli la spunta a quelli da tenere, poi conferma l'eliminazione.")

        tab_pul_post, tab_pul_dip, tab_pul_bianchi = st.tabs(["Postazioni senza turni", "Operatori senza turni", "Voci in bianco"])

        with tab_pul_post:
            ids_con_turni = set(df_turni['id_postazione']) if 'id_postazione' in df_turni.columns else set()
            post_vuote = df_post[~df_post['id_postazione'].isin(ids_con_turni)] if not df_post.empty else df_post
            if post_vuote.empty:
                st.success("Nessuna postazione senza turni.")
            else:
                df_pv = post_vuote[['id_postazione', 'nome_cliente', 'indirizzo_sede']].copy()
                df_pv.insert(0, "Elimina", True)
                edit_pv = st.data_editor(df_pv, column_config=COLONNE, use_container_width=True, hide_index=True, disabled=['id_postazione', 'nome_cliente', 'indirizzo_sede'], key="editor_pulizia_post")
                sel_pv = edit_pv[edit_pv['Elimina'] == True]['id_postazione'].tolist()
                conferma_pv = st.checkbox(f"Confermo l'eliminazione definitiva di {len(sel_pv)} postazioni", key="conf_pulizia_post")
                if st.button("Elimina le postazioni spuntate", type="primary", disabled=not (conferma_pv and sel_pv), key="btn_pulizia_post"):
                    for id_pv in sel_pv:
                        supabase.table("postazioni").delete().eq("id_postazione", id_pv).execute()
                    registra_log(adm["nome"], "PULIZIA_POSTAZIONI", f"Eliminate postazioni senza turni: {sel_pv}")
                    st.success(f"Eliminate {len(sel_pv)} postazioni.")
                    time.sleep(0.8)
                    st.rerun()

        with tab_pul_dip:
            if df_dip.empty:
                st.success("Nessun operatore registrato.")
            else:
                dip_vuoti = df_dip[df_dip.apply(lambda r: turni_del_dipendente(r['id_guardia'], r['cognome']).empty, axis=1)]
                if dip_vuoti.empty:
                    st.success("Nessun operatore senza turni.")
                else:
                    df_dv = dip_vuoti[[c for c in ['id_guardia', 'cognome', 'nome', 'email'] if c in dip_vuoti.columns]].copy()
                    df_dv.insert(0, "Elimina", True)
                    edit_dv = st.data_editor(df_dv, column_config=COLONNE, use_container_width=True, hide_index=True, disabled=[c for c in df_dv.columns if c != "Elimina"], key="editor_pulizia_dip")
                    sel_dv = edit_dv[edit_dv['Elimina'] == True]['id_guardia'].tolist()
                    conferma_dv = st.checkbox(f"Confermo l'eliminazione definitiva di {len(sel_dv)} operatori", key="conf_pulizia_dip")
                    if st.button("Elimina gli operatori spuntati", type="primary", disabled=not (conferma_dv and sel_dv), key="btn_pulizia_dip"):
                        for id_dv in sel_dv:
                            supabase.table("dipendenti").delete().eq("id_guardia", id_dv).execute()
                        registra_log(adm["nome"], "PULIZIA_OPERATORI", f"Eliminati operatori senza turni: {sel_dv}")
                        st.success(f"Eliminati {len(sel_dv)} operatori.")
                        time.sleep(0.8)
                        st.rerun()

        with tab_pul_bianchi:
            st.caption("Postazioni senza nome cliente e operatori senza cognome (es. righe create e lasciate vuote come G0.. o P0..). Compaiono anche se hanno dei turni collegati.")

            def _vuoto(v):
                return pd.isna(v) or str(v).strip().lower() in ("", "nan", "none")

            def _elimina_riga(tabella, colonna, valore):
                if _vuoto(valore):
                    supabase.table(tabella).delete().is_(colonna, "null").execute()
                    supabase.table(tabella).delete().eq(colonna, "").execute()
                else:
                    supabase.table(tabella).delete().eq(colonna, str(valore).strip()).execute()

            # Postazioni senza nome
            st.markdown("##### Postazioni senza nome")
            post_bianche = df_post[df_post['nome_cliente'].apply(_vuoto)] if not df_post.empty else df_post
            if post_bianche.empty:
                st.success("Nessuna postazione lasciata in bianco.")
            else:
                df_pb = post_bianche[['id_postazione', 'nome_cliente', 'indirizzo_sede']].copy()
                df_pb.insert(1, "Turni collegati", df_pb['id_postazione'].apply(lambda i: int((df_turni['id_postazione'] == i).sum()) if 'id_postazione' in df_turni.columns else 0))
                df_pb.insert(0, "Elimina", True)
                edit_pb = st.data_editor(df_pb, column_config=COLONNE, use_container_width=True, hide_index=True, disabled=[c for c in df_pb.columns if c != "Elimina"], key="editor_pulizia_post_bianche")
                sel_pb = edit_pb[edit_pb['Elimina'] == True]
                n_turni_pb = int(sel_pb['Turni collegati'].sum())
                if n_turni_pb > 0:
                    st.warning(f"Le postazioni selezionate hanno {n_turni_pb} turni collegati: li ritrovi in Postazioni, Turni da ricollegare.")
                conferma_pb = st.checkbox(f"Confermo l'eliminazione definitiva di {len(sel_pb)} postazioni senza nome", key="conf_pulizia_post_bianche")
                if st.button("Elimina le postazioni senza nome", type="primary", disabled=not (conferma_pb and len(sel_pb) > 0), key="btn_pulizia_post_bianche"):
                    for id_pb in sel_pb['id_postazione'].tolist():
                        _elimina_riga("postazioni", "id_postazione", id_pb)
                    registra_log(adm["nome"], "PULIZIA_POSTAZIONI_BIANCHE", f"Eliminate postazioni senza nome: {sel_pb['id_postazione'].tolist()}")
                    st.success(f"Eliminate {len(sel_pb)} postazioni senza nome.")
                    time.sleep(0.8)
                    st.rerun()

            # Operatori senza cognome
            st.markdown("##### Operatori senza cognome")
            dip_bianchi = df_dip[df_dip['cognome'].apply(_vuoto)] if not df_dip.empty else df_dip
            if dip_bianchi.empty:
                st.success("Nessun operatore lasciato in bianco.")
            else:
                df_db = dip_bianchi[[c for c in ['id_guardia', 'cognome', 'nome', 'email'] if c in dip_bianchi.columns]].copy()
                df_db.insert(1, "Turni collegati", df_db['id_guardia'].apply(lambda i: int((df_turni['id_guardia'].astype(str).str.strip().str.lower() == str(i).strip().lower()).sum()) if 'id_guardia' in df_turni.columns and not _vuoto(i) else 0))
                df_db.insert(0, "Elimina", True)
                edit_db = st.data_editor(df_db, column_config=COLONNE, use_container_width=True, hide_index=True, disabled=[c for c in df_db.columns if c != "Elimina"], key="editor_pulizia_dip_bianchi")
                sel_db = edit_db[edit_db['Elimina'] == True]
                if int(sel_db['Turni collegati'].sum()) > 0:
                    st.warning(f"Gli operatori selezionati hanno {int(sel_db['Turni collegati'].sum())} turni collegati: i turni NON verranno cancellati.")
                conferma_db = st.checkbox(f"Confermo l'eliminazione definitiva di {len(sel_db)} operatori senza cognome", key="conf_pulizia_dip_bianchi")
                if st.button("Elimina gli operatori senza cognome", type="primary", disabled=not (conferma_db and len(sel_db) > 0), key="btn_pulizia_dip_bianchi"):
                    for id_db in sel_db['id_guardia'].tolist():
                        _elimina_riga("dipendenti", "id_guardia", id_db)
                    registra_log(adm["nome"], "PULIZIA_OPERATORI_BIANCHI", f"Eliminati operatori senza cognome: {sel_db['id_guardia'].tolist()}")
                    st.success(f"Eliminati {len(sel_db)} operatori senza cognome.")
                    time.sleep(0.8)
                    st.rerun()

    # 9. AUDIT LOG
    elif menu_admin == "Registro modifiche":
        titolo("Registro modifiche", "Le ultime 500 operazioni fatte nel gestionale.")
        res_log = supabase.table("audit_log").select("*").order("id", desc=True).limit(500).execute()
        df_log = pd.DataFrame(res_log.data)
        if not df_log.empty:
            tabella(df_log, ['data_ora', 'autore', 'azione', 'dettagli'])
        else:
            st.info("Nessun log presente.")

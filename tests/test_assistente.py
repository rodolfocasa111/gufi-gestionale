"""Prove dell'assistente turni con database e Claude finti: python -m pytest tests"""
import io
import json
import sys
import threading
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import anthropic
import pytest
from PIL import Image

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE))
import assistente as a  # noqa: E402

OGGI = date.today()
G = lambda n: f"{OGGI + timedelta(days=n):%d/%m/%Y}"


def dati():
    def t(i, g, chi, cogn, post, da, al, cin=None):
        return dict(id_turno=i, data=g, id_guardia=chi, cognome_guardia=cogn, id_postazione=post, ora_inizio_prevista=da,
                    ora_fine_prevista=al, check_in_effettivo=cin, check_out_effettivo=None, registrato_da="x", foto_postazione=None,
                    gps_check_in=None, gps_check_out=None, created_at="2026-01-01")
    return {
        "dipendenti": [dict(id_guardia=i, cognome=c, nome=n, email="", password="segreta") for i, c, n in
                       (("G006", "Rossi", "Mario"), ("G020", "Verdi", "Luca"), ("G027", "BIANCHI", "PAOLO"))],
        "postazioni": [dict(id_postazione="P031", nome_cliente="Cantiere Nord", indirizzo_sede="Via Uno"),
                       dict(id_postazione="P039", nome_cliente="Magazzino Sud", indirizzo_sede="")],
        "turni": [t("T1", G(1), "G027", "BIANCHI", "P039", "18.00", "06:00"),
                  t("T2", G(2), "G020", "Verdi", "P031", "17.00", "24.00"),
                  t("T3", G(2), "G006", "Rossi", "P031", "24.00", "07.00"),
                  t("T4", G(0), "G027", "BIANCHI", "P039", "18.00", "06:00", cin="01/01/2026 18:00:00")],
        "audit_log": [],
        "app_impostazioni": [dict(id=1, attivo=False, minuti_controllo=120, minuti_risposta=15, raggio_metri=300, giorni_conservazione=30)],
        "app_posizioni": [], "app_controlli": [], "app_luoghi": [],
        "app_avvisi_impostazioni": [dict(id=1, minuti_primo=15, minuti_secondo=30, minuti_anticipo=60)],
        "app_avvisi_codici": [],
        "app_avvisi_iscritti": [dict(id=1, responsabile="Tiziana", tutto=False, creato="2026-12-29T10:00:00+00:00")],
        "app_avvisi": [dict(id=1, quando="2026-12-29T10:00:00.123+00:00", titolo="Entrata mancante", testo="IMI")],
    }


class Q:
    def __init__(s, db, nome): s.db, s.nome, s.f, s.op, s.val = db, nome, [], "select", None
    def select(s, *_): return s
    def order(s, *_, **__): return s
    def limit(s, *_): return s
    def range(s, i, f): s.r = (i, f); return s
    def eq(s, c, v): s.f.append(lambda r: r.get(c) == v); return s
    def neq(s, c, v): s.f.append(lambda r: r.get(c) not in (None, v)); return s
    def insert(s, v): s.op, s.val = "insert", v; return s
    def update(s, v): s.op, s.val = "update", v; return s
    def delete(s): s.op = "delete"; return s
    def execute(s):
        righe = s.db[s.nome]
        trovate = [r for r in righe if all(f(r) for f in s.f)]
        if s.op == "insert":
            righe.append(dict(s.val)); trovate = [s.val]
        elif s.op == "update":
            for r in trovate: r.update(s.val)
        elif s.op == "delete":
            s.db[s.nome] = [r for r in righe if r not in trovate]
        i, f = getattr(s, "r", (0, 10**9))
        return type("R", (), {"data": [dict(r) for r in trovate[i:f + 1]]})()


class DB:
    def __init__(s): s.d = dati()
    def table(s, n): return Q(s.d, n)


def op(tipo, **k):
    base = dict(id_turno=None, data=None, id_guardia=None, id_postazione=None, ora_inizio=None, ora_fine=None, motivo="m")
    return a.Operazione(tipo=tipo, **{**base, **k})


def righe(ops, d=None):
    d = d or dati()
    return a.controlla(ops, d["turni"], d["dipendenti"], d["postazioni"], OGGI)


CAMBI = [op("modifica", id_turno="T1", id_guardia="G006"), op("modifica", id_turno="T2", ora_fine="07:00"), op("elimina", id_turno="T3")]


def test_orari():
    assert [a.normalizza_ora(x) for x in ("17.00", "19,00", "7", "24:00", "24:30", "25:00", "", None)] == \
        ["17:00", "19:00", "07:00", "24:00", None, None, None, None]
    da, al = a.intervallo(date(2026, 12, 24), "24.00", "07.00")
    assert (da.day, da.hour, al.day, al.hour) == (25, 0, 25, 7)


def test_cambi_come_da_messaggio():
    r = righe(CAMBI)
    assert all(not x["errori"] and not x["avvisi"] for x in r)
    db = DB()
    fatte, non = a.applica(db, r, "Tiziana")
    assert len(fatte) == 3 and not non
    t = {x["id_turno"]: x for x in db.d["turni"]}
    assert t["T1"]["cognome_guardia"] == "Rossi" and t["T1"]["ora_inizio_prevista"] == "18:00"
    assert t["T2"]["ora_fine_prevista"] == "07:00" and "T3" not in t and len(t) == 3


def test_blocchi_e_avvisi():
    r = righe([op("modifica", id_turno="T4", id_guardia="G006"), op("elimina", id_turno="TX"),
               op("crea", data=G(3), id_guardia="G999", id_postazione="P999", ora_inizio="boh", ora_fine="07:00"),
               op("crea", data=G(2), id_guardia="G006", id_postazione="P039", ora_inizio="18:00", ora_fine="06:00")])
    assert r[0]["errori"] == ["turno già timbrato"] and r[1]["errori"] == ["turno non trovato"]
    assert r[2]["errori"] == ["operatore non trovato", "postazione non trovata", "orario non valido"]
    assert not r[3]["errori"] and "già in turno a Cantiere Nord" in r[3]["avvisi"][0]


def test_scontro_tra_due_righe():
    r = righe(CAMBI + [op("crea", data=G(2), id_guardia="G020", id_postazione="P039", ora_inizio="22:00", ora_fine="06:00")])
    assert [len(x["avvisi"]) for x in r] == [0, 0, 0, 1]


def test_turno_cambiato_nel_frattempo():
    r, db = righe(CAMBI), DB()
    db.d["turni"][0]["check_in_effettivo"] = "timbrato"
    db.d["turni"][1]["id_guardia"] = "G027"
    fatte, non = a.applica(db, r, "Tiziana")
    assert len(fatte) == 1 and len(non) == 2 and db.d["turni"][0]["id_guardia"] == "G027"


@pytest.fixture
def server():
    stato = {"stop": "end_turn", "codice": 200}

    class H(BaseHTTPRequestHandler):
        def log_message(s, *_): pass
        def do_POST(s):
            stato["corpo"] = json.loads(s.rfile.read(int(s.headers["content-length"])))
            stato["beta"] = s.headers.get("anthropic-beta")
            testo = a.Proposta(riepilogo="Tre cambi.", operazioni=CAMBI, dubbi=[]).model_dump_json()
            r = {"id": "m", "type": "message", "role": "assistant", "model": a.MODELLO, "stop_reason": stato["stop"], "stop_sequence": None,
                 "content": [{"type": "text", "text": testo}], "usage": {"input_tokens": 1, "output_tokens": 1}}
            if stato["codice"] != 200:
                r = {"type": "error", "error": {"type": "invalid_request_error", "message": "Your credit balance is too low"}}
            b = json.dumps(r).encode()
            s.send_response(stato["codice"]); s.send_header("content-type", "application/json"); s.send_header("content-length", str(len(b))); s.end_headers(); s.wfile.write(b)

    h = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=h.serve_forever, daemon=True).start()
    stato["client"] = anthropic.Anthropic(api_key="x", base_url=f"http://127.0.0.1:{h.server_port}", max_retries=0)
    yield stato
    h.shutdown()


def foto():
    b = io.BytesIO(); Image.new("RGBA", (4000, 3000)).save(b, format="PNG"); return b.getvalue()


def test_richiesta_a_claude(server):
    d = dati()
    contenuto = a.costruisci_messaggio(OGGI, d["dipendenti"], d["postazioni"], d["turni"], "", [foto()])
    p = a.chiedi_a_claude("x", contenuto, client=server["client"])
    corpo = server["corpo"]
    assert len(p.operazioni) == 3 and corpo["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in server["beta"]
    assert corpo["output_config"]["effort"] == "medium" and corpo["output_config"]["format"]["type"] == "json_schema"
    assert "segreta" not in json.dumps(corpo)
    server["stop"] = "schema_enforcement_failed"
    with pytest.raises(a.ErroreAssistente):
        a.chiedi_a_claude("x", contenuto, client=server["client"])
    server["codice"] = 400
    with pytest.raises(a.ErroreAssistente, match="credito"):
        a.chiedi_a_claude("x", contenuto, client=server["client"])


def apri(monkeypatch, utente, chiavi=True):
    import streamlit as st
    import supabase
    from streamlit.testing.v1 import AppTest
    st.cache_resource.clear()
    db = DB()
    monkeypatch.setattr(supabase, "create_client", lambda *_: db)
    at = AppTest.from_file(str(RADICE / "gestionale.py"), default_timeout=30)
    at.secrets.update(SUPABASE_URL="u", SUPABASE_KEY="k", **({"ANTHROPIC_API_KEY": "x"} if chiavi else {}))
    at.session_state.update(autenticato=True, ruolo="admin", utente_corrente={"id": utente, "nome": utente.title()}) \
        if hasattr(at.session_state, "update") else None
    for k, v in dict(autenticato=True, ruolo="admin", utente_corrente={"id": utente, "nome": utente.title()}).items():
        at.session_state[k] = v
    return at.run(), db


def messaggi(at):
    return " ".join(m.value for m in at.markdown)


def test_chat_tiziana(monkeypatch):
    storie = []

    def finto(chiave, contenuto, storia):
        storie.append(len(storia))
        return a.Proposta(riepilogo="Tre cambi.", operazioni=CAMBI, dubbi=["Prova dubbio"])
    monkeypatch.setattr(a, "chiedi_a_claude", finto)
    at, db = apri(monkeypatch, "tiziana")
    assert not at.exception
    at.chat_input[0].set_value("sabato Verdi 17-07").run()
    assert not at.exception and "Prova dubbio" in messaggi(at) and "sabato Verdi" in messaggi(at)
    at.chat_input[0].set_value("anzi, confermo").run()
    assert storie == [0, 2], "il secondo messaggio porta con sé il primo"
    assert len(db.d["turni"]) == 4, "niente salvato prima della conferma"
    at.checkbox(key="ass_riga_2_2").uncheck().run()
    at.button(key="ass_conferma").click().run()
    assert not at.exception and "Salvate 2" in messaggi(at)
    assert len(db.d["turni"]) == 4 and len(db.d["audit_log"]) == 2
    at.chat_input[0].set_value("altro cambio").run()
    assert storie[-1] == 0, "dopo il salvataggio si riparte dai turni aggiornati"
    at.button(key="ass_annulla").click().run()
    assert not at.exception and "Non ho salvato niente" in messaggi(at)


def test_chat_sessione_scaduta(monkeypatch):
    at, db = apri(monkeypatch, "tiziana")
    at.session_state["ultimo_accesso"] = 0
    at.run()
    assert not at.chat_input and "inattività" in at.warning[0].value


def test_chat_anche_per_rino(monkeypatch):
    monkeypatch.setattr(a, "chiedi_a_claude", lambda *_: a.Proposta(riepilogo="Tre cambi.", operazioni=CAMBI, dubbi=[]))
    at, db = apri(monkeypatch, "rino")
    at.chat_input[0].set_value("cambi").run()
    at.button(key="ass_conferma").click().run()
    assert not at.exception and "Salvate 3" in messaggi(at)
    assert {r["autore"] for r in db.d["audit_log"]} == {"Rino"}


def test_senza_chiave(monkeypatch):
    at, _ = apri(monkeypatch, "tiziana", chiavi=False)
    assert not at.exception and not at.chat_input and any("ANTHROPIC_API_KEY" in i.value for i in at.info)


def test_turni_da_controllare():
    base = dict(cognome_guardia="Rossi", ora_inizio_prevista="18:00", ora_fine_prevista="06:00")
    t = [dict(base, data=G(-6), id_guardia="G006", id_postazione="P031"), dict(base, data=G(-7), id_guardia="G006", id_postazione="P039"),
         dict(base, data=G(0), id_guardia="", id_postazione="P039"), dict(base, data=G(-3), id_guardia="G006", id_postazione="P031")]
    r = a.turni_da_controllare(t, dati()["postazioni"], OGGI)
    assert [(x[0], x[1]) for x in r] == [(OGGI, "Magazzino Sud"), (OGGI + timedelta(days=1), "Cantiere Nord")]
    assert "senza operatore" in r[0][2] and "Rossi 18:00-06:00" in r[1][2]


def apri_impostazioni(at, voce):
    at.sidebar.radio[0].set_value("Impostazioni").run()
    at.get("button_group")[0].set_value(voce).run()


def test_tutte_le_sezioni_si_aprono(monkeypatch):
    at, _ = apri(monkeypatch, "rino")
    voci = [o.split(": ", 1)[1] for o in at.sidebar.radio[0].options]
    assert voci[0] == "Gestione turni" and voci[-1] == "Impostazioni"
    for voce in voci[:-1]:
        if voce == "Archivio foto":  # chiede i file, che il database finto non ha
            continue
        at.sidebar.radio[0].set_value(voce).run()
        assert not at.exception and at.subheader[0].value == voce
    for voce in ("Dipendenti", "Postazioni", "Notifiche responsabili", "Controllo posizione", "Pulizia archivio", "Registro modifiche"):
        apri_impostazioni(at, voce)
        assert not at.exception and at.subheader[0].value == voce


def test_nuovo_turno_ed_eliminazione(monkeypatch):
    at, db = apri(monkeypatch, "rino")
    at.selectbox(key="nuovo_op").select("Verdi Luca (G020)").run()
    at.date_input(key="nuovo_data").set_value(OGGI + timedelta(days=2)).run()
    at.text_input(key="nuovo_inizio").input("18.00").run()
    assert "ha già un turno" in at.warning[0].value and at.button(key="nuovo_salva").disabled
    at.checkbox(key="nuovo_doppio").check().run()
    at.button(key="nuovo_salva").click().run()
    nuovo = db.d["turni"][-1]
    assert not at.exception and "Salvato" in at.success[0].value and len(db.d["turni"]) == 5
    assert (nuovo["id_guardia"], nuovo["id_postazione"], nuovo["data"], nuovo["ora_inizio_prevista"]) == ("G020", "P031", G(2), "18:00")
    assert db.d["audit_log"][-1]["azione"] == "CREAZIONE_TURNO"
    at.text_input(key="nuovo_fine").input("boh").run()
    assert any("orari" in e.value for e in at.error)
    assert at.button(key="elimina_salva").disabled, "senza spunte non si elimina"


def test_mappa(monkeypatch):
    at, db = apri(monkeypatch, "rino")
    t = db.d["turni"][3]
    adesso = f"{G(0)} 00:00:01"
    t.update(check_in_effettivo=adesso, gps_check_in="41.129500, 14.782100")
    db.d["turni"].append(dict(t, id_turno="T5", id_guardia="G006", cognome_guardia="Rossi", gps_check_in="Non rilevata"))
    db.d["turni"].append(dict(t, id_turno="T6", id_guardia="G020", cognome_guardia="Verdi"))
    from datetime import datetime, timezone
    db.d["app_posizioni"].append(dict(id_turno="T6", quando=datetime.now(timezone.utc).isoformat(), lat=41.2, lon=14.7, precisione=10, distanza=2500, simulata=False))
    at.sidebar.radio[0].set_value("Mappa in tempo reale").run()
    assert not at.exception and [m.value for m in at.metric[:3]] == ["3", "2", "1"]
    stati = dict(zip(at.dataframe[0].value["Operatore"], at.dataframe[0].value["Stato"]))
    assert "all'entrata" in stati["BIANCHI"] and "Nessuna posizione" in stati["Rossi"] and "Lontano" in stati["Verdi"]
    at.session_state["mappa_scelto"] = {"id_postazione": "P031", "id_guardia": "G020", "nome": "Verdi"}
    at.run()
    assert not at.exception and "Cantiere Nord" in messaggi(at)
    assert list(at.dataframe[0].value["Operatore"]) == ["Verdi", "Rossi"], "i due turni della postazione"
    assert set(at.dataframe[1].value["Postazione"]) == {"Cantiere Nord", "Magazzino Sud"}
    at.button(key="mappa_chiudi").click().run()
    assert not at.exception and "Tutti i turni di" not in messaggi(at)


def test_postazione_senza_turni(monkeypatch):
    """La prima postazione dell'elenco può non avere nessun turno: la pagina e la chat devono aprirsi lo stesso."""
    monkeypatch.setattr(sys.modules[__name__], "dati", lambda base=dati: (lambda d: d["postazioni"].append(
        dict(id_postazione="P099", nome_cliente="AAA vuota", indirizzo_sede="")) or d)(base()))
    at, db = apri(monkeypatch, "tiziana")
    assert not at.exception and "Nessun turno da mostrare" in messaggi(at) + " ".join(i.value for i in at.info)
    assert at.chat_input
    assert at.selectbox(key="elimina_post").value == "AAA vuota (P099)"


def test_mappa_postazioni(monkeypatch):
    """Le postazioni si vedono anche senza nessuno in servizio, con la posizione presa da dove è disponibile."""
    at, db = apri(monkeypatch, "rino")
    P = db.d["postazioni"]
    P[0]["indirizzo_sede"] = "41°52'18.7\"N 12°44'21.5\"E"
    P.append(dict(id_postazione="P050", nome_cliente="Ferma", indirizzo_sede="41.1024450 14.2244350"))
    P.append(dict(id_postazione="P051", nome_cliente="Sconosciuta", indirizzo_sede="41.5218.7 12.4421.5"))
    base = db.d["turni"][0]
    db.d["turni"][3]["check_in_effettivo"] = None
    for n, g in enumerate(["41.229565, 14.508582", "43.0200, 10.5220", "43.0202, 10.5222", "43.0204, 10.5224", "Non rilevata"]):
        db.d["turni"].append(dict(base, id_turno=f"V{n}", data=G(-9 - n), gps_check_in=g))
    db.d["turni"].append(dict(base, id_turno="V9", id_postazione="P051", gps_check_in="41.229565, 14.508582"))
    at.sidebar.radio[0].set_value("Mappa in tempo reale").run()
    assert not at.exception
    opzioni = at.selectbox(key="mappa_chi").options
    assert opzioni == ["Tutti", "Postazione Cantiere Nord (P031)", "Postazione Ferma (P050)", "Postazione Magazzino Sud (P039)"]
    assert "senza posizione: Sconosciuta." in " ".join(w.value for w in at.warning)
    vista = {}
    for nome, sigla in (("Cantiere Nord (P031)", "c"), ("Magazzino Sud (P039)", "m")):
        at.selectbox(key="mappa_chi").set_value(f"Postazione {nome}").run()
        v = at.session_state["mappa_vista"]
        vista[sigla] = (round(v.latitude, 4), round(v.longitude, 4))
    assert vista == {"c": (41.8719, 12.7393), "m": (43.0202, 10.5222)}
    at.toggle(key="mappa_tutte").set_value(False).run()
    assert not at.exception and not any("Ferma" in o for o in at.selectbox(key="mappa_chi").options)


def test_pagina_notifiche(monkeypatch):
    import hashlib
    at, db = apri(monkeypatch, "rino")
    apri_impostazioni(at, "Notifiche responsabili")
    assert not at.exception and "Tiziana" in " ".join(m.value for m in at.markdown)
    at.button(key="avvisi_codice").click().run()
    assert not at.exception
    codice = at.code[0].value.split("#codice=")[1]
    riga = db.d["app_avvisi_codici"][0]
    assert riga["responsabile"] == "Rino" and riga["codice_hash"] == hashlib.sha256(codice.encode()).hexdigest()
    assert all(codice not in str(r) for r in db.d["audit_log"])
    at.button(key="avvisi_via_1").click().run()
    assert not at.exception and db.d["app_avvisi_iscritti"] == []


def test_notifiche_non_installate(monkeypatch):
    at, db = apri(monkeypatch, "rino")
    del db.d["app_avvisi_impostazioni"]
    apri_impostazioni(at, "Notifiche responsabili")
    assert not at.exception and "non sono ancora attive" in at.info[0].value

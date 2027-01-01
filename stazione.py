#!/usr/bin/env python3
"""Sito Meteo: legge la pagina pubblica della stazione Davis Meteo POP di Cascina e scrive dati/cascina.json, che si pubblica insieme alla pagina.

Lo esegue GitHub Actions (.github/workflows/stazione.yml) ogni 10 minuti circa, nel repository «meteo».
Sola lettura dal web; solo dati meteo pubblici della stazione. La lettura della pagina è la stessa
dell'app locale Meteo Cascina (scarica.py): se cambia lì, va cambiata anche qui.
Minime, medie, tendenze e colori li calcola la pagina (index.html).
"""
import html, json, os, re, sys, time, urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

QUI = os.path.dirname(os.path.abspath(__file__))
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"
PAGINA = "https://www.meteopop.it/stazione-meteo-cascina/"
OBBLIGATORI = ("temperatura", "umidita", "pressione", "vento", "raffica", "pioggia_oggi", "rugiada")
SETTORI = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSO", "SO", "OSO", "O", "ONO", "NO", "NNO")
GRUPPI_ATTESI = ("Temperatura", "Umidità", "Vento", "Pressione", "Pioggia", "Biometeo e incendi")


class StrutturaCambiata(Exception):
    """La pagina è arrivata ma non si riesce più a leggerla: Meteo POP ha cambiato la grafica."""


def scarica(url, tentativi=3):
    ultimo = None
    for i in range(tentativi):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "it-IT,it;q=0.9"})
            with urllib.request.urlopen(req, timeout=40) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:
            ultimo = e
            time.sleep(5)
    raise RuntimeError(str(ultimo))


def testo(s):
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def numero(s):
    """'1.024,7 hPa' -> 1024.7 ; '2.9°C' -> 2.9 ; '-4.8' -> -4.8 ; altrimenti None."""
    if s is None:
        return None
    m = re.search(r"-?\d[\d.,]*", s)
    if not m:
        return None
    t = m.group(0)
    if "," in t:                      # formato italiano: punto = migliaia, virgola = decimali
        t = t.replace(".", "").replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


def data_ora(s):
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})\D+(\d{1,2}):(\d{2})", s or "")      # "30/12/2026 alle 11:28"
    if not m:
        return None
    g, me, a, h, mi = map(int, m.groups())
    return datetime(a, me, g, h, mi)


# ------------------------------------------------------------------ stazione di Cascina
def leggi_stazione(pag):
    # pagina ridisegnata da Meteo POP il 30/12/2026 (vedi riparazioni.md dell'app Meteo Cascina)
    vera = re.search(r"stazione meteo (di )?cascina", pag, re.I)      # è proprio la pagina della stazione (non un errore del sito)
    main = re.search(r"<main.*?</main>", pag, re.S)
    if not main:
        raise (StrutturaCambiata if vera else RuntimeError)("manca la sezione principale <main> della pagina")
    m = main.group(0)
    out = {"fonte": "Stazione Davis Meteo POP - Cascina", "url": PAGINA}

    agg = re.search(r'class="mp-observation-time">(.*?)</p>', m, re.S)
    dt = data_ora(testo(agg.group(1))) if agg else None
    if not dt:
        raise StrutturaCambiata("non trovo più l'orario del rilievo («Rilievo del …»)")
    out["aggiornamento"] = dt.strftime("%Y-%m-%dT%H:%M")

    # schede "Ultime misure": etichetta -> valore + riga sotto
    schede = {}
    for a in re.findall(r'<div class="mp-metric">(.*?)</div>', m, re.S):
        et = re.search(r"<dt>(.*?)</dt>", a, re.S)
        va = re.search(r"<strong[^>]*>(.*?)</strong>", a, re.S)
        so = re.search(r"<small>(.*?)</small>", a, re.S)
        if et and va:
            schede[testo(et.group(1))] = {"valore": testo(va.group(1)), "nota": testo(so.group(1)) if so else ""}
    # riepilogo ultime 24 ore
    riep = {}
    s24 = re.search(r'id="riepilogo".*?</section>', m, re.S)
    if s24:
        for et, va in re.findall(r"<dt>(.*?)</dt>\s*<dd>(.*?)</dd>", s24.group(0), re.S):
            riep[testo(et)] = testo(va)
        n = re.search(r"(\d+)\s+rilevazioni", s24.group(0))
        out["rilevazioni_24h"] = int(n.group(1)) if n else None
    # dati dettagliati: gruppo -> etichetta -> valore
    dett = {}
    for card in re.findall(r'<article class="mp-detail-card">(.*?)</article>', m, re.S):
        h3 = re.search(r"<h3>(.*?)</h3>", card, re.S)
        g = testo(h3.group(1)) if h3 else "?"
        dett[g] = {testo(a): testo(b) for a, b in re.findall(r"<li><span>(.*?)</span><strong>(.*?)</strong></li>", card, re.S)}
    tend = re.search(r"<strong>Tendenza Davis</strong>\s*·?(.*?)</p>", m, re.S)
    luna = re.search(r"<strong>Fase lunare</strong>\s*·?(.*?)</p>", m, re.S)

    def sc(k):
        return schede.get(k, {})

    def dv(g, k):
        return numero(dett.get(g, {}).get(k))

    def ds(g, k):
        v = dett.get(g, {}).get(k)
        return None if v in (None, "", "-", "–", "—") else v

    def estremo(k, i):      # "4,8 °C / 15,7 °C": i=0 minima, i=1 massima
        parti = (riep.get(k) or "").split(" / ")
        return numero(parti[i]) if len(parti) == 2 else None

    rug = re.search(r"rugiada\s*(-?[\d.,]+)", sc("Temperatura").get("nota", ""), re.I)
    # direzione: "ENE · 74°"; con vento assente la pagina scrive solo "Calma" e la direzione resta vuota
    sigla = gradi = None
    for d in (ds("Vento", "Direzione") or "", sc("Vento").get("nota", "")):
        s_, g_ = re.search(r"\b[NSEOW]{1,3}\b", d), re.search(r"(\d+(?:[.,]\d+)?)\s*°", d)
        sigla = sigla or (s_.group(0) if s_ else None)
        gradi = gradi if gradi is not None else (numero(g_.group(1)) if g_ else None)
    if gradi is None and sigla and sigla.replace("W", "O") in SETTORI:      # solo la sigla: centro del settore
        gradi = SETTORI.index(sigla.replace("W", "O")) * 22.5
    tend_p = ds("Pressione", "Tendenza")
    out["attuale"] = {
        "temperatura": numero(sc("Temperatura").get("valore")),
        # la pagina non scrive più «Percepita»: era sempre uguale all'indice di calore, che c'è ancora
        "percepita": dv("Biometeo e incendi", "Indice di calore"),
        "rugiada": numero(rug.group(1)) if rug else dv("Biometeo e incendi", "Punto di rugiada"),
        "umidita": numero(sc("Umidità").get("valore")),
        "vento": numero(sc("Vento").get("valore")),
        "raffica": numero(sc("Raffica").get("valore")),
        "direzione_sigla": sigla,
        "direzione_gradi": gradi,
        "pressione": numero(sc("Pressione").get("valore")),
        "tendenza_pressione": tend_p.lower() if tend_p else None,
        "pioggia_oggi": numero(sc("Pioggia del giorno").get("valore")),
        "intensita_pioggia": numero(sc("Pioggia del giorno").get("nota")),
        "heat_index": dv("Biometeo e incendi", "Indice di calore"),
        "fwi": dv("Biometeo e incendi", "FWI semplificato"),
        "fwi_classe": ds("Biometeo e incendi", "Classe indicativa"),
    }
    out["oggi"] = {
        "temp_max": dv("Temperatura", "Massima oggi"), "ora_temp_max": ds("Temperatura", "Ora massima"),
        "temp_min": dv("Temperatura", "Minima oggi"), "ora_temp_min": ds("Temperatura", "Ora minima"),
        "umid_max": dv("Umidità", "Massima oggi"), "ora_umid_max": ds("Umidità", "Ora massima"),
        "umid_min": dv("Umidità", "Minima oggi"), "ora_umid_min": ds("Umidità", "Ora minima"),
        "raffica_max": dv("Vento", "Raffica massima oggi"), "ora_raffica_max": ds("Vento", "Ora raffica massima"),
        "press_min": dv("Pressione", "Minima oggi"), "press_max": dv("Pressione", "Massima oggi"),
        "rugiada_max": dv("Biometeo e incendi", "Punto di rugiada massimo"), "rugiada_min": dv("Biometeo e incendi", "Punto di rugiada minimo"),
    }
    out["mese"] = {
        "temp_max": dv("Temperatura", "Massima mensile"), "temp_min": dv("Temperatura", "Minima mensile"),
        "umid_max": dv("Umidità", "Massima mensile"), "umid_min": dv("Umidità", "Minima mensile"),
        "vento_max": dv("Vento", "Massima mensile"),
        "press_min": dv("Pressione", "Minima mensile"), "press_max": dv("Pressione", "Massima mensile"),
        "pioggia": dv("Pioggia", "Pioggia mensile"),
    }
    out["anno"] = {
        "temp_max": dv("Temperatura", "Massima annuale"), "temp_min": dv("Temperatura", "Minima annuale"),
        "umid_max": dv("Umidità", "Massima annuale"), "umid_min": dv("Umidità", "Minima annuale"),
        "vento_max": dv("Vento", "Massima annuale"),
        "press_min": dv("Pressione", "Minima annuale"), "press_max": dv("Pressione", "Massima annuale"),
        "pioggia": dv("Pioggia", "Pioggia annuale"),
    }
    out["ultime_24h"] = {
        "temp_min": estremo("Temperatura min / max", 0), "temp_max": estremo("Temperatura min / max", 1),
        "umid_min": estremo("Umidità min / max", 0), "umid_max": estremo("Umidità min / max", 1),
        "raffica_max": numero(riep.get("Raffica massima")),
        "press_min": estremo("Pressione min / max", 0), "press_max": estremo("Pressione min / max", 1),
        "intensita_pioggia_max": numero(riep.get("Intensità massima pioggia")),
        "heat_index_max": numero(riep.get("Indice di calore massimo")), "fwi_max": numero(riep.get("Indice incendi massimo")),
    }
    mancano = [k for k in OBBLIGATORI if out["attuale"].get(k) is None]
    if mancano:
        raise StrutturaCambiata("non riesco più a leggere: " + ", ".join(mancano))
    gruppi = [g for g in GRUPPI_ATTESI if g not in dett]
    if gruppi or not riep:
        raise StrutturaCambiata("mancano le sezioni: " + ", ".join(gruppi + ([] if riep else ["Riepilogo ultime 24 ore"])))
    out["tendenza_davis"] = testo(tend.group(1)) if tend else None
    out["fase_lunare"] = testo(luna.group(1)) if luna else None
    # tutto il testo originale, nel caso la pagina cambi nome a qualche voce
    out["originale"] = {"schede": schede, "riepilogo_24h": riep, "dettagli": dett}
    return out, m, dt


# grafici SVG della pagina: ogni linea è una serie di 24 ore, un punto ogni 30 minuti (media, o massimo per raffiche e pioggia);
# i valori si leggono dalla riga «Scala da … a … · dal … al …» sotto il grafico
GRAFICI = {"Temperatura": "temperatura", "Umidità relativa": "umidita", "Pressione atmosferica": "pressione",
           "Vento medio": "vento", "Raffiche": "raffica", "Intensità della pioggia": "intensita_pioggia",
           "Punto di rugiada": "rugiada", "Indice di calore": "heat_index", "Indice incendi semplificato": "fwi"}


def senza_anno(g, me, h, mi, dt):
    """'29/12 11:32' -> data completa, con l'anno più vicino all'orario del rilievo."""
    possibili = []
    for anno in (dt.year - 1, dt.year, dt.year + 1):
        try:
            possibili.append(datetime(anno, int(me), int(g), int(h), int(mi)))
        except ValueError:      # 29 febbraio
            pass
    return min(possibili, key=lambda d: abs(d - dt))


def leggi_grafici(m, dt):
    serie = {}
    for box in m.split('<div class="mp-chart-box">')[1:]:
        h3 = re.search(r"<h3>(.*?)</h3>", box, re.S)
        nome = GRAFICI.get(testo(h3.group(1))) if h3 else None
        riga = re.search(r'class="mp-chart-scale">(.*?)</p>', box, re.S)
        if not nome or not riga:
            continue
        sc = re.search(r"Scala da (-?[\d.,]+).*? a (-?[\d.,]+).*?dal (\d+)/(\d+) (\d+):(\d+) al (\d+)/(\d+) (\d+):(\d+)", testo(riga.group(1)))
        assi = [tuple(map(float, a)) for a in re.findall(r'<line x1="([\d.]+)" y1="([\d.]+)" x2="([\d.]+)" y2="([\d.]+)" class="mp-chart-axis"', box)]
        if not sc or not assi:
            continue
        vmin, vmax = numero(sc.group(1)), numero(sc.group(2))
        inizio, fine = senza_anno(*sc.groups()[2:6], dt), senza_anno(*sc.groups()[6:10], dt)
        x0, x1 = min(a[0] for a in assi), max(a[2] for a in assi)
        y_top, y_bot = min(a[1] for a in assi), max(a[3] for a in assi)
        # più linee se mancano dati in una fascia; un punto isolato può essere un cerchio
        punti = [tuple(map(float, p.split(","))) for linea in re.findall(r'<polyline points="([^"]+)"', box) for p in linea.split()]
        punti += [(float(x), float(y)) for x, y in re.findall(r'<circle[^>]*?cx="([\d.]+)"[^>]*?cy="([\d.]+)"', box)]
        if len(punti) < 2 or vmin is None or vmax is None or x1 <= x0 or y_bot <= y_top:
            continue
        dur = (fine - inizio).total_seconds()
        valori = {}
        for x, y in sorted(punti):
            t = inizio + timedelta(seconds=dur * (x - x0) / (x1 - x0))
            valori[t.strftime("%Y-%m-%dT%H:%M")] = round(vmin + (y_bot - y) / (y_bot - y_top) * (vmax - vmin), 1)
        serie[nome] = [[ora, v] for ora, v in valori.items()]
    return serie


# ------------------------------------------------------------------ stazioni Ecowitt vicine (CLAUDE.md, eccezione 11)
# Cascina: le 4 stazioni Ecowitt di privati entro 2 km dal centro, scelte da Tommaso il 27/12/2026.
# Contagem: le 4 stazioni Ecowitt più vicine al CENTRO della città (mai l'indirizzo dell'apto 403), entro 10 km e con dati recenti.
# Si legge la mappa di ecowitt.net con l'account di Tommaso (segreti ECOWITT_ACCOUNT / ECOWITT_PASSWORD).
# Sul sito vanno solo i valori meteo e la distanza: mai nomi, posizioni o sigle dei proprietari.
ECOWITT = "https://www.ecowitt.net"
ZONE = {
    "cascina": {"centro": (43.676, 10.555), "riquadro": (10.52, 43.65, 10.59, 43.70), "id": (229524, 75779, 337524, 189140), "tz": "Europe/Rome"},
    "contagem": {"centro": (-19.9317, -44.0539), "riquadro": (-44.15, -20.02, -43.96, -19.84), "id": None, "raggio_km": 10, "quante": 4,
                 "max_minuti": 120, "tz": "America/Sao_Paulo"},
}
VARIABILI = ("temp", "humidity", "wind", "windgustmph", "pressure", "hourlyrainin", "dailyrainin")
TUTTE = VARIABILI + ("pm25", "solarradiation", "weeklyrainin", "monthlyrainin", "yearlyrainin", "last24hrainin", "lightning_num")
CHIAVI = {"temp": "temp", "humidity": "humidity", "wind": "speed", "windgustmph": "windgustmph", "pressure": "baromrelin",
          "hourlyrainin": "hourlyrainin", "dailyrainin": "dailyrainin"}


def distanza(centro, lat, lon):
    import math
    r = math.radians
    a = math.sin(r(lat - centro[0]) / 2) ** 2 + math.cos(r(centro[0])) * math.cos(r(lat)) * math.sin(r(lon - centro[1]) / 2) ** 2
    return round(2 * 6371 * math.asin(math.sqrt(a)), 1)


def leggi_ecowitt():
    """{zona: [stazioni]} per tutte le ZONE, con un solo accesso a ecowitt.net."""
    import http.cookiejar, urllib.parse
    account, password = os.environ.get("ECOWITT_ACCOUNT"), os.environ.get("ECOWITT_PASSWORD")
    if not account or not password:
        raise RuntimeError("mancano le credenziali Ecowitt")
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def post(percorso, campi):
        req = urllib.request.Request(ECOWITT + percorso, data=urllib.parse.urlencode(campi).encode(), headers={"User-Agent": UA})
        with op.open(req, timeout=40) as r:
            return json.loads(r.read().decode("utf-8", "replace"))

    if str(post("/user/site/login", {"account": account, "password": password}).get("errcode")) != "0":
        raise RuntimeError("accesso a Ecowitt non riuscito")
    esito = {}
    try:
        for zona, Z in ZONE.items():
            try:
                staz = {}
                lngsw, latsw, lngne, latne = Z["riquadro"]
                for var in VARIABILI:
                    campi = {"deviceid": 0, "lngsw": lngsw, "latsw": latsw, "lngne": lngne, "latne": latne, "zoom": 12, "type": 1}
                    campi.update({v: ("select" if v == var else "reject") for v in TUTTE})
                    d = post("/index/get_geojson_data", campi)
                    for f in ((d.get("data_meter") or {}).get("features") or []):
                        pr = f.get("properties", {})
                        if Z["id"] is not None and pr.get("id") not in Z["id"]:
                            continue
                        x = staz.setdefault(pr.get("id"), {})
                        if "distanza_km" not in x:
                            lon, lat = map(float, f["geometry"]["coordinates"])
                            x["distanza_km"] = distanza(Z["centro"], lat, lon)
                        if pr.get("t"):
                            x["_t"] = int(pr["t"])
                            x["ora"] = datetime.fromtimestamp(int(pr["t"]), ZoneInfo(Z["tz"])).strftime("%Y-%m-%dT%H:%M")
                        k = CHIAVI[var]
                        v = pr.get(k + "_v")
                        x[var] = {"valore": numero(str(v)) if v not in (None, "", "-", "--") else None, "unita": pr.get(k + "_u")}
                        if var == "wind":
                            x["direzione_gradi"] = pr.get("angle")
                lista = sorted(staz.values(), key=lambda s: s.get("distanza_km", 99))
                if Z["id"] is None:            # Contagem: le più vicine, entro il raggio, con dati recenti
                    ora = time.time()
                    lista = [s for s in lista if s.get("distanza_km", 99) <= Z["raggio_km"] and ora - s.get("_t", 0) <= Z["max_minuti"] * 60][:Z["quante"]]
                for s_ in lista:
                    s_.pop("_t", None)
                esito[zona] = lista
            except Exception as e:
                print("❌ Ecowitt %s:" % zona, str(e)[:200])
    finally:
        try:
            post("/user/site/logout", {})
        except Exception:
            pass
    return esito


# ------------------------------------------------------------------ Contagem: METAR degli aeroporti (stessa lettura dell'app locale Meteo Contagem)
TZ_C = ZoneInfo("America/Sao_Paulo")
METAR = "https://aviationweather.gov/api/data/metar?ids=SBBH,SBCF&format=json&hours=30"
NOMI_AERO = {"SBBH": "Aeroporto di Pampulha", "SBCF": "Aeroporto di Confins"}
DIST_AERO = {"SBBH": 11, "SBCF": 35}


def umidita(t, td):
    import math
    if t is None or td is None:
        return None
    a, b = 17.625, 243.04
    return round(100 * math.exp(a * td / (b + td) - a * t / (b + t)), 0)


def kmh(nodi):
    return None if nodi is None else round(nodi * 1.852, 1)


def visib_km(v):
    if v is None:
        return None
    try:
        x = float(str(v).replace("+", ""))
    except ValueError:
        return None
    return 10.0 if str(v).endswith("+") else round(x * 1.609, 1)


def misura(m):
    t, td, wd = m.get("temp"), m.get("dewp"), m.get("wdir")
    ora = datetime.fromisoformat(m["reportTime"].replace("Z", "+00:00")).astimezone(TZ_C).strftime("%Y-%m-%dT%H:%M") if m.get("reportTime") else None
    return {"stazione": m.get("icaoId"), "nome": NOMI_AERO.get(m.get("icaoId"), m.get("name")), "distanza_km": DIST_AERO.get(m.get("icaoId")),
            "ora": ora, "temperatura": t, "rugiada": td, "umidita": umidita(t, td), "vento": kmh(m.get("wspd")), "raffica": kmh(m.get("wgst")),
            "direzione_gradi": wd if isinstance(wd, (int, float)) else None, "vento_variabile": wd == "VRB",
            "pressione": m.get("altim"), "visibilita_km": visib_km(m.get("visib")), "fenomeni": m.get("wxString"),
            "nubi": m.get("clouds") or [], "metar": m.get("rawOb")}


def leggi_metar():
    with urllib.request.urlopen(urllib.request.Request(METAR, headers={"User-Agent": "meteo-sito/1.0"}), timeout=40) as r:
        dati = json.loads(r.read().decode("utf-8"))
    per = {}
    for m in dati:
        x = misura(m)
        if x["ora"]:
            per.setdefault(x["stazione"], []).append(x)
    for v in per.values():
        v.sort(key=lambda x: x["ora"])
    sbbh, sbcf = per.get("SBBH", []), per.get("SBCF", [])
    if not sbbh and not sbcf:
        raise RuntimeError("nessun METAR di Pampulha o Confins")
    # misura attuale: Pampulha; di notte (aeroporto chiuso) Confins, se più recente di oltre 90 minuti
    attuale = sbbh[-1] if sbbh else sbcf[-1]
    if sbbh and sbcf and sbcf[-1]["ora"] > sbbh[-1]["ora"]:
        d = (datetime.fromisoformat(sbcf[-1]["ora"]) - datetime.fromisoformat(sbbh[-1]["ora"])).total_seconds()
        if d > 90 * 60:
            attuale = sbcf[-1]
    # serie: Pampulha, e Confins nelle ore in cui Pampulha non trasmette
    ore = {x["ora"][:13] for x in sbbh}
    campi = ("stazione", "ora", "temperatura", "rugiada", "umidita", "vento", "raffica", "direzione_gradi", "pressione", "visibilita_km")
    serie = [{k: x[k] for k in campi} for x in sbbh] + [{k: x[k] for k in campi} for x in sbcf if x["ora"][:13] not in ore]
    serie.sort(key=lambda x: x["ora"])
    return {"fonte": "METAR SBBH / SBCF da aviationweather.gov", "attuale": attuale, "aggiornamento": attuale["ora"], "serie": serie}


def precedenti(nome):
    try:
        with urllib.request.urlopen("https://perrymason199.github.io/meteo/dati/%s.json?t=%d" % (nome, time.time()), timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        print("dati precedenti di %s non disponibili:" % nome, e)
        return {}


def salva(nome, doc):
    os.makedirs(os.path.join(QUI, "dati"), exist_ok=True)
    with open(os.path.join(QUI, "dati", nome + ".json"), "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))


def main():
    adesso = datetime.now(ZoneInfo("Europe/Rome")).strftime("%Y-%m-%dT%H:%M:%S")
    adesso_c = datetime.now(TZ_C).strftime("%Y-%m-%dT%H:%M:%S")
    cas = {"fonte": "Stazione Davis Meteo POP - Cascina", "url": PAGINA, "scaricato": adesso}
    con = {"fonte": "METAR degli aeroporti di Belo Horizonte", "scaricato": adesso_c}
    try:
        staz, m, dt = leggi_stazione(scarica(PAGINA))
        staz.pop("originale", None)
        cas["stazione"], cas["serie_24h"] = staz, leggi_grafici(m, dt)
        print("ok Davis", staz["aggiornamento"], staz["attuale"]["temperatura"], "°C;", len(cas["serie_24h"]), "grafici")
    except Exception as e:
        print("❌ stazione Davis di Cascina:", e)
    try:
        con["metar"] = leggi_metar()
        a = con["metar"]["attuale"]
        print("ok METAR", a["stazione"], a["ora"], a["temperatura"], "°C;", len(con["metar"]["serie"]), "misure")
    except Exception as e:
        print("❌ METAR di Contagem:", str(e)[:200])
    try:
        eco = leggi_ecowitt()
        if "cascina" in eco:
            cas["ecowitt"], cas["ecowitt_scaricato"] = eco["cascina"], adesso
            print("ok Ecowitt Cascina:", len(eco["cascina"]), "stazioni", [s.get("temp", {}).get("valore") for s in eco["cascina"]])
        if "contagem" in eco:
            con["ecowitt"], con["ecowitt_scaricato"] = eco["contagem"], adesso_c
            print("ok Ecowitt Contagem:", len(eco["contagem"]), "stazioni", [(s.get("distanza_km"), s.get("temp", {}).get("valore")) for s in eco["contagem"]])
    except Exception as e:
        print("❌ stazioni Ecowitt:", str(e)[:200])
    # quello che non si è letto in questo giro si prende dall'ultima pubblicazione
    for nome, doc, chiavi in (("cascina", cas, ("stazione", "serie_24h", "ecowitt", "ecowitt_scaricato")),
                              ("contagem", con, ("metar", "ecowitt", "ecowitt_scaricato"))):
        if any(k not in doc for k in chiavi):
            prima = precedenti(nome)
            for k in chiavi:
                if k not in doc and k in prima:
                    doc[k] = prima[k]
    if "stazione" not in cas and "metar" not in con:
        return 1
    salva("cascina", cas)
    salva("contagem", con)
    return 0


if __name__ == "__main__":
    sys.exit(main())

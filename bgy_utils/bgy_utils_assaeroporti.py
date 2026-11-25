import os, io, re, json, requests, openpyxl
from datetime import datetime

IATA_META_IT = {
    "AHO": {"city": "Alghero", "name": "Alghero"}, "AOI": {"city": "Ancona", "name": "Ancona"},
    "BRI": {"city": "Bari", "name": "Bari"}, "BGY": {"city": "Bergamo", "name": "Orio al Serio"},
    "BLQ": {"city": "Bologna", "name": "Bologna"}, "BZO": {"city": "Bolzano", "name": "Bolzano"},
    "VBS": {"city": "Brescia", "name": "Montichiari"}, "BDS": {"city": "Brindisi", "name": "Brindisi"},
    "CAG": {"city": "Cagliari", "name": "Cagliari"}, "CTA": {"city": "Catania", "name": "Catania"},
    "CIY": {"city": "Comiso", "name": "Comiso"}, "CRV": {"city": "Crotone", "name": "Crotone"},
    "CUF": {"city": "Cuneo", "name": "Cuneo"}, "FLR": {"city": "Firenze", "name": "Firenze"},
    "FOG": {"city": "Foggia", "name": "Foggia"}, "FRL": {"city": "Forli", "name": "Forli"},
    "GOA": {"city": "Genova", "name": "Genova"}, "GRS": {"city": "Grosseto", "name": "Grosseto"},
    "SUF": {"city": "Lamezia Terme", "name": "Lamezia Terme"}, "LMP": {"city": "Lampedusa", "name": "Lampedusa"},
    "LIN": {"city": "Milano Linate", "name": "Linate"}, "MXP": {"city": "Milano Malpensa", "name": "Malpensa"},
    "NAP": {"city": "Napoli", "name": "Napoli"}, "OLB": {"city": "Olbia", "name": "Olbia"},
    "PMO": {"city": "Palermo", "name": "Palermo"}, "PMF": {"city": "Parma", "name": "Parma"},
    "PEG": {"city": "Perugia", "name": "Perugia"}, "PSR": {"city": "Pescara", "name": "Pescara"},
    "PSA": {"city": "Pisa", "name": "Pisa"}, "REG": {"city": "Reggio Calabria", "name": "Reggio Calabria"},
    "RMI": {"city": "Rimini", "name": "Rimini"}, "CIA": {"city": "Roma Ciampino", "name": "Ciampino"},
    "FCO": {"city": "Roma Fiumicino", "name": "Fiumicino"}, "QSR": {"city": "Salerno", "name": "Salerno"},
    "TAR": {"city": "Taranto", "name": "Taranto"}, "TRN": {"city": "Torino", "name": "Torino"},
    "TPS": {"city": "Trapani", "name": "Trapani"}, "TSF": {"city": "Treviso", "name": "Treviso"},
    "TRS": {"city": "Trieste", "name": "Trieste"}, "VCE": {"city": "Venezia", "name": "Venezia"},
    "VRN": {"city": "Verona", "name": "Verona"}
}

def _pnum(v):
    if v is None or v == "": return None
    if isinstance(v, (int, float)): return int(round(v)) if float(v).is_integer() else round(float(v), 1)
    s = re.sub(r"[^0-9,.-]", "", str(v)).strip().replace(".", "").replace(",", ".")
    try: f = float(s); return int(round(f)) if f.is_integer() else round(f, 1)
    except Exception: return None

def _miata(lbl):
    c = re.sub(r"\(\^?\)", "", str(lbl or "")).strip().lower().replace("?", "i")
    for k, v in IATA_META_IT.items():
        if c.startswith(v["city"].lower()): return k
    return None

def _fetch_xls(sess, y, m):
    r = sess.get(f"https://data-upload.assaeroporti.com/download-export-last/{y}/{m}", timeout=(5, 10))
    if r.status_code != 200 or not r.content.startswith(b"PK"): return {}
    wb = openpyxl.load_workbook(io.BytesIO(r.content), read_only=True, data_only=True)
    rows = list(wb.active.iter_rows(values_only=True)); wb.close()
    hi, cm = 1, {"name": 1, "mov": 2, "pax": 4, "cargo": 6}
    for idx, row in enumerate(rows[:10]):
        cells = [str(c or "").strip().lower() for c in (row or [])]
        if any("aeroport" in c for c in cells):
            hi, cm = idx, {}
            for ci, c in enumerate(cells):
                if "aeroport" in c: cm["name"] = ci
                elif "moviment" in c and "mov" not in cm: cm["mov"] = ci
                elif "passegger" in c and "pax" not in cm: cm["pax"] = ci
                elif ("cargo" in c or "merc" in c) and "cargo" not in cm: cm["cargo"] = ci
            break
    out = {}
    for row in rows[hi + 1:]:
        if not row or cm.get("name", 1) >= len(row): continue
        iata = _miata(row[cm["name"]])
        if not iata: continue
        g = lambda k: row[cm[k]] if (k in cm and cm[k] < len(row)) else None
        g1 = lambda k: row[cm[k] + 1] if (k in cm and cm[k] + 1 < len(row)) else None
        out[iata] = {"movimenti": _pnum(g("mov")), "movimenti_yoy": _pnum(g1("mov")), "passeggeri": _pnum(g("pax")), "passeggeri_yoy": _pnum(g1("pax")), "cargo_ton": _pnum(g("cargo")), "cargo_yoy": _pnum(g1("cargo"))}
    return out

def sync_assaeroporti_history(years=(2025, 2026), force=False):
    p_cfg = "bgy_config/config_assaeroporti.json"
    cfg = json.load(open(p_cfg, "r", encoding="utf-8-sig")) if os.path.exists(p_cfg) else {}
    aps, ybgy = cfg.setdefault("airports", {}), cfg.setdefault("years", {})
    sess = requests.Session(); sess.headers.update({"User-Agent": "Mozilla/5.0"})
    ytd = {}
    for y in years:
        for m in range(1, 13):
            d = _fetch_xls(sess, y, m)
            if not d: break
            ytd[(y, m)] = d
            if m == 12 or y == datetime.now().year:
                for k, v in d.items(): aps.setdefault(k, {"monthly": {}, "annual": {}})["annual"][str(y)] = dict(v, last_month=m)
                if "BGY" in d: ybgy[str(y)] = dict(d["BGY"], fonte="assaeroporti_auto", data_aggiornamento=datetime.now().strftime("%Y-%m-%d"), last_month=m)
    for (y, m), cur_map in sorted(ytd.items()):
        ym = f"{y}-{m:02d}"
        for k, cur in cur_map.items():
            if m == 1: mov, pax, cgo = cur["movimenti"], cur["passeggeri"], cur["cargo_ton"]
            elif (y, m - 1) in ytd and k in ytd[(y, m - 1)]:
                prv = ytd[(y, m - 1)][k]
                mov, pax, cgo = max(0, (cur["movimenti"] or 0) - (prv["movimenti"] or 0)), max(0, (cur["passeggeri"] or 0) - (prv["passeggeri"] or 0)), round(max(0.0, (cur["cargo_ton"] or 0) - (prv["cargo_ton"] or 0)), 1)
            else: continue
            aps.setdefault(k, {"monthly": {}, "annual": {}})["monthly"][ym] = {"movimenti": mov, "movimenti_yoy": None, "passeggeri": pax, "passeggeri_yoy": None, "cargo_ton": cgo, "cargo_yoy": None}
    cfg["updated_at"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    json.dump(cfg, open(p_cfg, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return cfg

def fetch_assaeroporti_data(year=None):
    y = int(year) if year else datetime.now().year - 1
    return (sync_assaeroporti_history(years=(y,), force=True).get("years") or {}).get(str(y))

def get_bgy_official_stats(year):
    p_cfg = "bgy_config/config_assaeroporti.json"
    return (json.load(open(p_cfg, "r", encoding="utf-8-sig")).get("years") or {}).get(str(year), {}) if os.path.exists(p_cfg) else {}

def save_bgy_official_stats(year, data): return True
def download_assaeroporti_html(year=None, force=False): return None
def get_comparison(year, our_pax, our_mov=None):
    off = get_bgy_official_stats(year) or {}
    return {"year": str(year), "official": off, "has_official": bool(off), "ours": {"passeggeri": int(our_pax or 0), "movimenti": int(our_mov or 0)}}
def get_comparison_summary(year, our_pax, our_mov=None):
    off = get_bgy_official_stats(year) or {}
    return f"Anno {year} - BGY Ufficiale PAX: {off.get('passeggeri', 'N/D')} | Stima: {our_pax}"

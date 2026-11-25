"""bgy_scanners/bgy_scanner_airports.py - Scanner comparativo per i 16 scali di riferimento."""
import argparse, os, re, sys, time
from datetime import datetime, date
from zoneinfo import ZoneInfo
import requests
from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from bgy_core.bgy_logger import get_logger
from bgy_core.bgy_config_manager import config_manager
from bgy_core import bgy_db, bgy_update_rules as rules

logger = get_logger("ScannerAirports")
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36", "Accept-Language": "en-US,en;q=0.9"}
MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
CARGO_KW = ("cargo", "freight", "express", "dhl", "fedex", "ups", "tnt", "amazon", "post", "mail")

def _mins(hhmm):
    try:
        h, m = str(hhmm).strip().split(":")[:2]
        return int(h) * 60 + int(m)
    except Exception:
        return None

def _is_night(hhmm, start="23:00", end="06:00"):
    m, s, e = _mins(hhmm), _mins(start), _mins(end)
    if None in (m, s, e): return False
    return (m >= s or m < e) if s > e else (s <= m < e)

def _parse_date(d_str, now_loc):
    m = re.match(r"^(\d{1,2})\s+([A-Za-z]{3})", (d_str or "").strip())
    if not m: return now_loc.date()
    day, mon = int(m.group(1)), MONTHS.get(m.group(2).lower(), now_loc.month)
    yr = now_loc.year - (1 if mon == 12 and now_loc.month == 1 else 0) + (1 if mon == 1 and now_loc.month == 12 else 0)
    try: return date(yr, mon, day)
    except ValueError: return now_loc.date()

def _eff_delay(status, sched):
    if not status or any(k in status.lower() for k in ("cancel", "divert")): return None, None
    m = re.search(r"(\d{1,2}:\d{2})", status)
    if not m: return None, None
    eff = m.group(1).zfill(5)
    sm, em = _mins(sched), _mins(eff)
    if sm is None or em is None: return eff, None
    d = em - sm
    return eff, (d + 1440 if d < -720 else (d - 1440 if d > 720 else d))

def _category(cs, al):
    c, a = (cs or "").upper(), (al or "").lower()
    if c[:3] in rules._CARGO_AIRLINES or c[:2] in rules._CARGO_AIRLINES or any(k in a for k in CARGO_KW): return "cargo"
    if c[:3] in rules._CHARTER_AIRLINES or c[:2] in rules._CHARTER_AIRLINES: return "charter"
    return "passeggeri"

def _parse_rows(html, mov, iata, now_loc, n_cfg):
    soup = BeautifulSoup(html, "html.parser")
    tbl = soup.find("table")
    flights = []
    if tbl:
        for tr in tbl.find_all("tr"):
            cells = tr.find_all(["td", "th"])
            if len(cells) < 7: continue
            txt = [c.get_text(" ", strip=True) for c in cells]
            if not re.match(r"^\d{1,2}:\d{2}$", txt[0]): continue
            sched = txt[0].zfill(5)
            cs = re.sub(r"\s+", "", txt[4]).upper()[:20]
            if not cs: continue
            al = re.sub(r"\s+\d+$", "", txt[5]).strip()
            eff, dly = _eff_delay(txt[6], sched)
            flights.append({
                "airport_iata": iata, "data_riferimento": _parse_date(txt[1], now_loc),
                "tipo_movimento": mov, "callsign_volo": cs, "orario_schedulato": sched,
                "orario_effettivo": eff, "ritardo_minuti": dly, "stato_volo": txt[6].strip(),
                "compagnia_aerea": al, "destinazione_origine": txt[3].strip(),
                "destinazione_iata": txt[2].strip().upper()[:4],
                "categoria_volo": _category(cs, al),
                "is_notturno": _is_night(sched, n_cfg.get("start", "23:00"), n_cfg.get("end", "06:00")),
                "has_cs_badge": bool(re.search(r"\s+\d+$", txt[5].strip())), "is_codeshare": False,
            })
    p_a = soup.find("a", class_=re.compile(r"prev-flights"))
    n_a = soup.find("a", class_=re.compile(r"next-flights"))
    nav = {
        "prev": (p_a.get("data-ts"), p_a.get("data-page")) if p_a and p_a.get("data-ts") else None,
        "next": (n_a.get("data-ts"), n_a.get("data-page")) if n_a and n_a.get("data-ts") else None,
    }
    return flights, nav

def _fetch_dir(ap, direction, cfg):
    iata, mov = ap["iata"].upper(), ("D" if direction == "departures" else "A")
    now_loc = datetime.now(ZoneInfo(ap.get("timezone", "Europe/Rome")))
    n_cfg = ap.get("night_window") or cfg.get("night_window", {"start": "23:00", "end": "06:00"})
    url = cfg.get("base_url", "https://www.avionio.com/en/airport/{iata}/{direction}").format(iata=iata.lower(), direction=direction)
    to, dly, mp = int(cfg.get("http_timeout_sec", 15)), float(cfg.get("request_delay_sec", 0.8)), int(cfg.get("max_pages_per_direction", 3))
    dedup = {}
    def _merge(items):
        for it in items:
            k = (it["data_riferimento"], it["tipo_movimento"], it["callsign_volo"], it["orario_schedulato"])
            if k not in dedup or (it["orario_effettivo"] and not dedup[k]["orario_effettivo"]): dedup[k] = it
    r = requests.get(url, headers=HEADERS, timeout=to)
    if r.status_code != 200: return []
    rows, nav = _parse_rows(r.text, mov, iata, now_loc, n_cfg)
    _merge(rows)
    for side in ("prev", "next"):
        cur = nav.get(side)
        for _ in range(mp):
            if not cur or not cur[0] or not cur[1]: break
            time.sleep(dly)
            rp = requests.get(f"{url}?ts={cur[0]}&page={cur[1]}", headers=dict(HEADERS, **{"X-Requested-With": "XMLHttpRequest"}), timeout=to)
            if rp.status_code != 200: break
            pr, pnav = _parse_rows(rp.text, mov, iata, now_loc, n_cfg)
            if not pr: break
            _merge(pr); cur = pnav.get(side)
    flights = list(dedup.values())
    slots = {}
    for f in flights:
        if f["destinazione_iata"]: slots.setdefault((f["data_riferimento"], f["tipo_movimento"], f["orario_schedulato"], f["destinazione_iata"]), []).append(f)
    for grp in slots.values():
        if len(grp) > 1:
            grp.sort(key=lambda x: (0 if x["has_cs_badge"] else 1, x["callsign_volo"]))
            for sec in grp[1:]: sec["is_codeshare"] = True
    return flights

def _save_to_db(flights):
    if not flights or not bgy_db.is_enabled(): return 0
    conn = bgy_db.get_connection()
    if not conn: return 0
    up_sql = """INSERT INTO airport_compare_flights (
        airport_iata, data_riferimento, tipo_movimento, callsign_volo, orario_schedulato,
        orario_effettivo, ritardo_minuti, stato_volo, compagnia_aerea, destinazione_origine,
        destinazione_iata, categoria_volo, is_notturno, is_codeshare, fonte, updated_at
    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'avionio',NOW())
    ON CONFLICT (airport_iata, data_riferimento, tipo_movimento, callsign_volo, orario_schedulato) DO UPDATE SET
        orario_effettivo = COALESCE(EXCLUDED.orario_effettivo, airport_compare_flights.orario_effettivo),
        ritardo_minuti = COALESCE(EXCLUDED.ritardo_minuti, airport_compare_flights.ritardo_minuti),
        stato_volo = EXCLUDED.stato_volo, categoria_volo = EXCLUDED.categoria_volo,
        is_notturno = EXCLUDED.is_notturno, is_codeshare = EXCLUDED.is_codeshare, updated_at = NOW();"""
    rl_sql = """INSERT INTO airport_compare_daily (
        airport_iata, data_riferimento, movimenti_totali, decolli_totali, atterraggi_totali,
        movimenti_notturni, decolli_notturni, atterraggi_notturni, movimenti_cargo, movimenti_linea,
        movimenti_charter, voli_con_ritardo_calc, ritardo_medio_min, voli_in_ritardo_15, scan_count, updated_at
    ) SELECT airport_iata, data_riferimento,
        COUNT(*) FILTER (WHERE NOT is_codeshare),
        COUNT(*) FILTER (WHERE NOT is_codeshare AND tipo_movimento='D'),
        COUNT(*) FILTER (WHERE NOT is_codeshare AND tipo_movimento='A'),
        COUNT(*) FILTER (WHERE NOT is_codeshare AND is_notturno),
        COUNT(*) FILTER (WHERE NOT is_codeshare AND is_notturno AND tipo_movimento='D'),
        COUNT(*) FILTER (WHERE NOT is_codeshare AND is_notturno AND tipo_movimento='A'),
        COUNT(*) FILTER (WHERE NOT is_codeshare AND categoria_volo='cargo'),
        COUNT(*) FILTER (WHERE NOT is_codeshare AND categoria_volo='passeggeri'),
        COUNT(*) FILTER (WHERE NOT is_codeshare AND categoria_volo='charter'),
        COUNT(*) FILTER (WHERE NOT is_codeshare AND ritardo_minuti IS NOT NULL),
        ROUND(AVG(ritardo_minuti) FILTER (WHERE NOT is_codeshare AND ritardo_minuti IS NOT NULL)::numeric, 1),
        COUNT(*) FILTER (WHERE NOT is_codeshare AND ritardo_minuti >= 15), 1, NOW()
    FROM airport_compare_flights WHERE airport_iata=%s AND data_riferimento=%s GROUP BY airport_iata, data_riferimento
    ON CONFLICT (airport_iata, data_riferimento) DO UPDATE SET
        movimenti_totali=EXCLUDED.movimenti_totali, decolli_totali=EXCLUDED.decolli_totali, atterraggi_totali=EXCLUDED.atterraggi_totali,
        movimenti_notturni=EXCLUDED.movimenti_notturni, decolli_notturni=EXCLUDED.decolli_notturni, atterraggi_notturni=EXCLUDED.atterraggi_notturni,
        movimenti_cargo=EXCLUDED.movimenti_cargo, movimenti_linea=EXCLUDED.movimenti_linea, movimenti_charter=EXCLUDED.movimenti_charter,
        voli_con_ritardo_calc=EXCLUDED.voli_con_ritardo_calc, ritardo_medio_min=EXCLUDED.ritardo_medio_min,
        voli_in_ritardo_15=EXCLUDED.voli_in_ritardo_15, scan_count=airport_compare_daily.scan_count+1, updated_at=NOW();"""
    touched = set()
    try:
        with conn.cursor() as cur:
            for f in flights:
                cur.execute(up_sql, (f["airport_iata"], f["data_riferimento"], f["tipo_movimento"], f["callsign_volo"], f["orario_schedulato"], f["orario_effettivo"], f["ritardo_minuti"], f["stato_volo"], f["compagnia_aerea"], f["destinazione_origine"], f["destinazione_iata"], f["categoria_volo"], f["is_notturno"], f["is_codeshare"]))
                touched.add((f["airport_iata"], f["data_riferimento"]))
            for iata, ref_d in sorted(touched): cur.execute(rl_sql, (iata, ref_d))
        conn.commit()
    finally: conn.close()
    return len(flights)

def run_airports_scan(scope="all", iata=None, max_pages=None, dry_run=False):
    cfg = config_manager.get_airports_compare_config()
    if not cfg.get("enabled", True): return {"ok": True, "skipped": True, "flights": 0}
    if max_pages is not None: cfg = dict(cfg, max_pages_per_direction=int(max_pages))
    airports = cfg.get("airports", [])
    if iata: airports = [a for a in airports if a.get("iata", "").upper() == iata.upper()]
    elif scope and scope.lower() != "all": airports = [a for a in airports if a.get("scope", "").lower() == scope.lower()]
    if not airports: return {"ok": False, "flights": 0, "airports": 0}
    total_saved, summary = 0, {}
    for ap in airports:
        code = ap["iata"].upper()
        try:
            dep = _fetch_dir(ap, "departures", cfg)
            time.sleep(float(cfg.get("request_delay_sec", 0.8)))
            arr = _fetch_dir(ap, "arrivals", cfg)
            all_f = dep + arr
            phys = sum(1 for f in all_f if not f["is_codeshare"])
            night_p = sum(1 for f in all_f if not f["is_codeshare"] and f["is_notturno"])
            if not dry_run: _save_to_db(all_f)
            total_saved += len(all_f)
            summary[code] = {"raw": len(all_f), "physical": phys, "night": night_p}
            logger.info(f"[{code}] acquisiti {len(all_f)} record (fisici={phys}, notturni={night_p})")
        except Exception as e:
            logger.error(f"[{code}] errore scansione: {e}")
            summary[code] = {"error": str(e)}
        time.sleep(float(cfg.get("request_delay_sec", 0.8)))
    return {"ok": True, "airports": len(airports), "flights": total_saved, "details": summary}

if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Scanner Confronto Aeroporti")
    p.add_argument("--scope", default="all", choices=["all", "lombardia", "italia", "europa"])
    p.add_argument("--iata", default=None)
    p.add_argument("--pages", type=int, default=None)
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    print(run_airports_scan(scope=args.scope, iata=args.iata, max_pages=args.pages, dry_run=args.dry_run))

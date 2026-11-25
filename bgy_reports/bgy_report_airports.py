"""bgy_reports/bgy_report_airports.py - Aggregatore CSV-con-JSON Confronto Aeroporti."""
import json, os, sys
from datetime import datetime, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from bgy_core.bgy_logger import get_logger
from bgy_core.bgy_config_manager import config_manager
from bgy_core import bgy_db, bgy_wordpress
from bgy_core.bgy_paths import OUTPUT_DIR

logger = get_logger("ReportAirports")
AIRPORTS_PREFIX = "# BGY Monitoring Suite - CONFRONTO AEROPORTI - dati JSON sotto questa riga\n"

def _attach_official_history(payload):
    cfg_path = os.path.join("bgy_config", "config_assaeroporti.json")
    try:
        if not os.path.exists(cfg_path) or (time.time() - os.path.getmtime(cfg_path)) >= 604800:
            from bgy_utils.bgy_utils_assaeroporti import sync_assaeroporti_history
            sync_assaeroporti_history(years=(datetime.now().year - 1, datetime.now().year), force=True)
    except Exception:
        pass
    if not os.path.exists(cfg_path):
        return payload
    try:
        with open(cfg_path, "r", encoding="utf-8-sig") as f:
            hist_cfg = json.load(f)
    except Exception:
        return payload
    assa_aps = hist_cfg.get("airports", {}) or {}
    euro_aps = hist_cfg.get("eurostat", {}) or {}
    for iata, node in (payload.get("airports", {}) or {}).items():
        eu_ap = euro_aps.get(iata, {}) or {}
        as_ap = assa_aps.get(iata, {}) or {}
        monthly = dict(eu_ap.get("monthly", {}) or {})
        annual = dict(eu_ap.get("annual", {}) or {})
        for ym, vals in (as_ap.get("monthly", {}) or {}).items():
            base = dict(monthly.get(ym, {}))
            base.update({k: v for k, v in vals.items() if v is not None})
            base["source"] = "Assaeroporti"
            monthly[ym] = base
        for y, vals in (as_ap.get("annual", {}) or {}).items():
            base = dict(annual.get(y, {}))
            base.update({k: v for k, v in vals.items() if v is not None})
            base["source"] = "Assaeroporti"
            annual[y] = base
        for ym, vals in monthly.items():
            vals.setdefault("source", "Eurostat")
        for y, vals in annual.items():
            vals.setdefault("source", "Eurostat")
        node["official_history"] = {
            "monthly": dict(sorted(monthly.items())),
            "annual": dict(sorted(annual.items())),
        }
    from bgy_utils.bgy_utils_assaeroporti import IATA_META_IT
    payload["assaeroporti_all"] = {k: {"iata": k, "city": IATA_META_IT.get(k, {}).get("city", k), "name": IATA_META_IT.get(k, {}).get("name", k), "official_history": {"monthly": dict(sorted((v.get("monthly") or {}).items())), "annual": dict(sorted((v.get("annual") or {}).items()))}} for k, v in assa_aps.items()}
    return payload

def generate_airports_report(days=120):
    cfg = config_manager.get_airports_compare_config()
    if not cfg.get("enabled", True) or not bgy_db.is_enabled():
        return False, "Modulo disabilitato"
    conn = bgy_db.get_connection()
    if not conn:
        return False, "Nessuna connessione DB"
    d_to, d_from = datetime.now().date(), datetime.now().date() - timedelta(days=days)
    bgy_meta = dict(cfg.get("bgy_reference", {}), iata="BGY", scope="benchmark")
    payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "monitoring_started": "2026-11-18",
        "period": {"from": str(d_from), "to": str(d_to)},
        "bgy_reference": bgy_meta,
        "airports": {"BGY": {"meta": bgy_meta, "daily": []}},
    }
    for ap in cfg.get("airports", []):
        payload["airports"][ap["iata"]] = {"meta": ap, "daily": []}
    sql_cmp = """SELECT airport_iata, data_riferimento::text, movimenti_totali, decolli_totali, atterraggi_totali,
                 movimenti_notturni, movimenti_cargo, movimenti_linea, movimenti_charter, voli_con_ritardo_calc,
                 ritardo_medio_min, voli_in_ritardo_15 FROM airport_compare_daily WHERE data_riferimento >= %s ORDER BY data_riferimento"""
    sql_bgy = """SELECT data_calendario::text, COUNT(*),
                 SUM(CASE WHEN direzione_sacbo='D' THEN 1 ELSE 0 END),
                 SUM(CASE WHEN direzione_sacbo='A' THEN 1 ELSE 0 END),
                 SUM(CASE WHEN orario_schedulato >= '23:00:00' OR orario_schedulato < '06:00:00' THEN 1 ELSE 0 END),
                 SUM(CASE WHEN tipo_movimento LIKE 'Cargo%%' THEN 1 ELSE 0 END),
                 SUM(CASE WHEN tipo_movimento = 'Passeggeri' THEN 1 ELSE 0 END),
                 SUM(CASE WHEN tipo_movimento LIKE 'Charter%%' THEN 1 ELSE 0 END),
                 SUM(CASE WHEN timestamp IS NOT NULL AND orario_schedulato IS NOT NULL THEN 1 ELSE 0 END),
                 AVG(CASE WHEN timestamp IS NOT NULL AND orario_schedulato IS NOT NULL
                          THEN GREATEST(-180, LEAST(360, EXTRACT(EPOCH FROM (timestamp - (data_calendario + orario_schedulato))) / 60.0))
                          ELSE NULL END),
                 SUM(CASE WHEN timestamp IS NOT NULL AND orario_schedulato IS NOT NULL
                           AND EXTRACT(EPOCH FROM (timestamp - (data_calendario + orario_schedulato))) / 60.0 >= 15 THEN 1 ELSE 0 END)
                 FROM h24_reports WHERE data_calendario >= %s AND data_calendario < CURRENT_DATE AND is_scheduled = TRUE
                 GROUP BY data_calendario ORDER BY data_calendario"""
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT MIN(data_riferimento)::text FROM airport_compare_daily")
            m_row = cur.fetchone()
            if m_row and m_row[0]:
                payload["monitoring_started"] = m_row[0]
            cur.execute(sql_bgy, (d_from,))
            for r in cur.fetchall():
                payload["airports"]["BGY"]["daily"].append({
                    "date": r[0], "mov_tot": int(r[1] or 0), "dep": int(r[2] or 0), "arr": int(r[3] or 0),
                    "night": int(r[4] or 0), "cargo": int(r[5] or 0), "pax": int(r[6] or 0), "charter": int(r[7] or 0),
                    "delays_calc": int(r[8] or 0), "delay_avg": round(float(r[9] or 0.0), 1), "delay_15": int(r[10] or 0)
                })
            cur.execute(sql_cmp, (d_from,))
            for r in cur.fetchall():
                if r[0] in payload["airports"]:
                    payload["airports"][r[0]]["daily"].append({
                        "date": r[1], "mov_tot": r[2], "dep": r[3], "arr": r[4], "night": r[5],
                        "cargo": r[6], "pax": r[7], "charter": r[8], "delays_calc": r[9],
                        "delay_avg": float(r[10] or 0), "delay_15": r[11]
                    })
    except Exception as e:
        return False, f"DB Error: {e}"
    finally:
        conn.close()
    payload = _attach_official_history(payload)
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    out_path = os.path.join(OUTPUT_DIR, "bgy-airports.csv")
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(AIRPORTS_PREFIX)
        json.dump(payload, f, ensure_ascii=True, separators=(',', ':'))
    logger.info(f"Report aeroporti generato: {out_path}")
    return True, out_path

def export_airports_and_publish(days=120):
    ok, res = generate_airports_report(days=days)
    if not ok:
        return False, res
    if not bgy_wordpress.is_enabled():
        return True, f"CSV-JSON locale salvato ({res}), WP disabilitato"
    pub_ok, msg, url = bgy_wordpress.publish_json(res)
    return (True, f"Pubblicato: {url}") if pub_ok else (False, f"Errore: {msg}")

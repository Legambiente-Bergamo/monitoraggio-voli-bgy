"""
bgy_utils/bgy_utils_eurostat.py - Serie storiche mensili e annuali Eurostat (avia_paoc / avia_tf_aca).
Versione 1.0.0
"""
import os
import json
import requests
from datetime import datetime
from bgy_core.bgy_logger import get_logger

logger = get_logger("Eurostat")

SDMX_BASE = "https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/data"

# Mappatura codici Eurostat (PAESE_ICAO) -> IATA monitorati
EUROSTAT_AIRPORTS = {
    "IT_LIME": "BGY",
    "IT_LIMC": "MXP",
    "IT_LIML": "LIN",
    "IT_LIPO": "VBS",
    "IT_LIRF": "FCO",
    "IT_LIPE": "BLQ",
    "IT_LIPZ": "VCE",
    "IT_LIRN": "NAP",
    "IT_LICC": "CTA",
    "IT_LIPX": "VRN",
    "DE_EDDF": "FRA",
    "CH_LSZH": "ZRH",
    "UK_EGLL": "LHR",
    "UK_EGSS": "STN",
    "FR_LFPG": "CDG",
    "NL_EHAM": "AMS",
    "ES_LEMD": "MAD",
}


def _fetch_sdmx_series(dataset, filter_expr, start_period="2023-01"):
    """
    Interroga l'API SDMX JSON 2.0 di Eurostat e ritorna dict {rep_airp: {period: val}}.
    """
    url = f"{SDMX_BASE}/{dataset}/{filter_expr}"
    params = {"format": "JSON", "lang": "en", "startPeriod": start_period}
    try:
        r = requests.get(url, params=params, timeout=45)
        if r.status_code != 200:
            logger.warning(f"Eurostat {dataset} HTTP {r.status_code}")
            return {}
        data = r.json()
        dims = data.get("dimension", {})
        rep_dim = dims.get("rep_airp", {}).get("category", {}).get("index", {})
        time_dim = dims.get("time", {}).get("category", {}).get("index", {})
        inv_rep = {v: k for k, v in rep_dim.items()}
        inv_time = {v: k for k, v in time_dim.items()}

        # Ordine dimensioni nell'indice flat
        dim_ids = data.get("id", [])
        dim_sizes = data.get("size", [])
        rep_pos = dim_ids.index("rep_airp")
        time_pos = dim_ids.index("time")

        # Stride per decodificare chiave flat
        strides = [1] * len(dim_sizes)
        for i in range(len(dim_sizes) - 2, -1, -1):
            strides[i] = strides[i + 1] * dim_sizes[i + 1]

        out = {}
        for flat_k, val in (data.get("value", {}) or {}).items():
            if val is None:
                continue
            idx = int(flat_k)
            r_idx = (idx // strides[rep_pos]) % dim_sizes[rep_pos]
            t_idx = (idx // strides[time_pos]) % dim_sizes[time_pos]
            rep_code = inv_rep.get(r_idx)
            per_code = inv_time.get(t_idx)
            iata = EUROSTAT_AIRPORTS.get(rep_code)
            if iata and per_code:
                out.setdefault(iata, {})[per_code] = int(round(float(val)))
        return out
    except Exception as e:
        logger.error(f"Errore Eurostat {dataset}: {e}")
        return {}


def sync_eurostat_history(start_year=2023):
    """
    Scarica passeggeri (avia_paoc: M.PAS.PAS_CRD.TOTAL) e movimenti commerciali (avia_tf_aca: M.FLIGHT.TOTAL)
    per tutti gli scali europei e italiani e salva in config_assaeroporti.json.
    """
    rep_list = "+".join(EUROSTAT_AIRPORTS.keys())
    pax_m = _fetch_sdmx_series("avia_paoc", f"M.PAS.PAS_CRD.TOTAL.{rep_list}", f"{start_year}-01")
    mov_m = _fetch_sdmx_series("avia_tf_aca", f"M.FLIGHT.TOTAL.{rep_list}", f"{start_year}-01")

    cfg_path = "bgy_config/config_assaeroporti.json"
    cfg = json.load(open(cfg_path, "r", encoding="utf-8")) if os.path.exists(cfg_path) else {}
    eu_node = cfg.setdefault("eurostat", {})

    all_iatas = sorted(set(list(pax_m.keys()) + list(mov_m.keys())))
    for iata in all_iatas:
        ap = eu_node.setdefault(iata, {"monthly": {}, "annual": {}})
        periods = sorted(set(list(pax_m.get(iata, {}).keys()) + list(mov_m.get(iata, {}).keys())))
        by_year = {}
        for p in periods:
            if len(p) != 7:
                continue
            px = pax_m.get(iata, {}).get(p)
            mv = mov_m.get(iata, {}).get(p)
            ap["monthly"][p] = {"passeggeri": px, "movimenti": mv}
            y = p[:4]
            by_year.setdefault(y, {"pax": 0, "mov": 0, "months": 0})
            if px is not None:
                by_year[y]["pax"] += px
                by_year[y]["months"] += 1
            if mv is not None:
                by_year[y]["mov"] += mv

        # Calcola % YoY mensile e annuale
        for p in sorted(ap["monthly"].keys()):
            prev_p = f"{int(p[:4]) - 1}{p[4:]}"
            cur = ap["monthly"][p]
            prv = ap["monthly"].get(prev_p, {})
            if cur.get("passeggeri") and prv.get("passeggeri"):
                cur["passeggeri_yoy"] = round(((cur["passeggeri"] - prv["passeggeri"]) / prv["passeggeri"]) * 100, 1)
            if cur.get("movimenti") and prv.get("movimenti"):
                cur["movimenti_yoy"] = round(((cur["movimenti"] - prv["movimenti"]) / prv["movimenti"]) * 100, 1)

        for y, agg in sorted(by_year.items()):
            ann = {"passeggeri": agg["pax"] or None, "movimenti": agg["mov"] or None, "months": agg["months"]}
            prev_y = by_year.get(str(int(y) - 1))
            if prev_y and prev_y["months"] == agg["months"] and prev_y["pax"] and ann["passeggeri"]:
                ann["passeggeri_yoy"] = round(((ann["passeggeri"] - prev_y["pax"]) / prev_y["pax"]) * 100, 1)
            if prev_y and prev_y["months"] == agg["months"] and prev_y["mov"] and ann["movimenti"]:
                ann["movimenti_yoy"] = round(((ann["movimenti"] - prev_y["mov"]) / prev_y["mov"]) * 100, 1)
            ap["annual"][y] = ann

    cfg["eurostat_updated_at"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    json.dump(cfg, open(cfg_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    logger.info(f"Eurostat sincronizzato per {len(all_iatas)} scali: {all_iatas}")
    return cfg

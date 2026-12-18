"""
bgy_tools/check_sacbo_pista28.py
Versione 1.2.0

Scarica le autorizzazioni per la Pista 28 dal sito SACBO (Clima Acustico).
Confronta i decolli radar con le autorizzazioni (RADAR-16).

Novità v1.2.0:
- compare_radar_vs_sacbo() legge la copertura effettiva della lista SACBO
  (data minima e massima) e limita il confronto a quel periodo.
  SACBO pubblica le autorizzazioni con 3-4 mesi di ritardo: il confronto
  "ultimi N giorni" non ha senso se SACBO non ha ancora pubblicato quei dati.
- Restituisce un messaggio chiaro sulla copertura:
  "SACBO copre fino al X. Confronto limitato a quel periodo."
- Non genera alert se SACBO è in ritardo (è la norma, non un'anomalia).

Novità v1.1.0:
- Fix query SQL: CAST(orario_schedulato AS DATE) non è valido (è TIME).
- URL e timeout letti da config_data.json > sacbo_pista28 (con fallback).
"""
import re
import requests
from datetime import datetime, timedelta
from bgy_core import bgy_db
from bgy_core.bgy_config_manager import config_manager
from bgy_core.bgy_logger import get_logger

logger = get_logger("CheckSacbo28")

URL_DEFAULT = "https://www.milanbergamoairport.it/it/clima-acutistico/"
TIMEOUT_DEFAULT = 20
USER_AGENT_DEFAULT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
RETENTION_DAYS_DEFAULT = 180
SACBO_LAG_TOLERANCE_DAYS = 7  # se SACBO è più vecchio di 7 giorni, è "in ritardo"


def _get_config():
    try:
        cfg = config_manager.get_data_config() or {}
        s = cfg.get("sacbo_pista28", {}) or {}
    except Exception:
        s = {}
    return {
        "url": s.get("url", URL_DEFAULT),
        "timeout": int(s.get("timeout", TIMEOUT_DEFAULT)),
        "user_agent": s.get("user_agent", USER_AGENT_DEFAULT),
        "retention_days": int(s.get("retention_days", RETENTION_DAYS_DEFAULT)),
    }


def fetch_and_parse():
    """Scarica la pagina SACBO e estrae i voli autorizzati in deroga."""
    cfg = _get_config()
    logger.info(f"Scaricamento pagina Clima Acustico SACBO: {cfg['url']}")
    try:
        headers = {'User-Agent': cfg['user_agent']}
        resp = requests.get(cfg['url'], headers=headers, timeout=cfg['timeout'])
        resp.raise_for_status()

        text = re.sub(r'</p>|</div>|<br>|</h\d>|</li>', '\n', resp.text)
        text = re.sub(r'<[^>]+>', ' ', text)
        text = re.sub(r'[ \t]+', ' ', text)

        results = []
        chunks = re.split(r'\bvolo\b', text, flags=re.IGNORECASE)

        for i in range(1, len(chunks)):
            chunk = chunks[i]
            match = re.search(
                r'^\s*([A-Z0-9]+)\s+decollo\s+ore\s+(\d{2}:\d{2})\s+locali\s+del\s+(\d{2}/\d{2}/\d{4})',
                chunk, re.IGNORECASE
            )
            if match:
                cs = match.group(1).strip().upper()
                hhmm = match.group(2)
                ddmmyyyy = match.group(3)

                context = chunks[i - 1][-300:] if i > 0 else ""

                motivo = "non specificato"
                if "meteo" in context.lower() or "condizioni meteorologiche" in context.lower():
                    motivo = "meteo"
                elif "traffico" in context.lower() or "congestione" in context.lower():
                    motivo = "traffico"

                try:
                    dt = datetime.strptime(ddmmyyyy, "%d/%m/%Y")
                    data_iso = dt.strftime("%Y-%m-%d")
                except ValueError:
                    continue

                results.append({
                    "callsign": cs,
                    "orario": hhmm,
                    "data_riferimento": data_iso,
                    "motivo": motivo
                })

        return results
    except Exception as e:
        logger.error(f"Errore durante il fetch SACBO: {e}")
        return []


def save_to_db(flights):
    """Salva le autorizzazioni nel DB, filtrando gli ultimi N giorni."""
    if not flights:
        return

    cfg = _get_config()
    inseriti = 0
    cutoff_date = (datetime.now() - timedelta(days=cfg["retention_days"])).strftime("%Y-%m-%d")

    for f in flights:
        if f["data_riferimento"] < cutoff_date:
            continue

        sql = """
        INSERT INTO sacbo_pista28_authorizations (callsign, data_riferimento, orario, motivo)
        VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING
        """
        ok, _ = bgy_db.execute_query(
            sql, (f["callsign"], f["data_riferimento"], f["orario"], f["motivo"])
        )
        if ok:
            inseriti += 1

    logger.info(f"✅ Salvati {inseriti} nuovi voli autorizzati (su {len(flights)} trovati).")


def _get_sacbo_coverage():
    """Legge data minima e massima della lista SACBO nel DB."""
    sql = "SELECT MIN(data_riferimento), MAX(data_riferimento), COUNT(*) FROM sacbo_pista28_authorizations"
    ok, rows = bgy_db.execute_query(sql)
    if not ok or not rows or not rows[0] or rows[0][0] is None:
        return None, None, 0
    return rows[0][0], rows[0][1], int(rows[0][2])


def compare_radar_vs_sacbo(days=None):
    """
    RADAR-16: Confronta i decolli su Pista 28 visti dal radar con le autorizzazioni SACBO.
    Usa la data di calendario effettiva del decollo (timestamp::date).

    v1.2.0: il confronto è limitato al periodo coperto da SACBO.
    SACBO pubblica le autorizzazioni con 3-4 mesi di ritardo: confrontare
    "ultimi N giorni" con una lista che si ferma a luglio 2026 genera
    falsi positivi (i decolli recenti risultano "non autorizzati" solo
    perché SACBO non si è ancora pronunciato).

    Ritorna (ok, msg):
      - (True, "SACBO copre fino al X. Nessuna anomalia nel periodo coperto.")
      - (False, "SACBO copre fino al X. Trovate N anomalie nel periodo coperto.")
      - (False, "SACBO non ha ancora pubblicato autorizzazioni.")
      - (False, "Errore lettura DB: ...")
    """
    sacbo_min, sacbo_max, sacbo_count = _get_sacbo_coverage()

    if sacbo_count == 0:
        logger.warning("⚠️ Lista SACBO vuota: nessuna autorizzazione nel DB.")
        return True, "SACBO non ha ancora pubblicato autorizzazioni. Confronto non eseguibile."

    oggi = datetime.now().date()
    lag_days = (oggi - sacbo_max).days if sacbo_max else None

    # Se days è specificato, limita il confronto a quel periodo.
    # Altrimenti, confronta tutto il periodo coperto da SACBO.
    if days is not None:
        requested_cutoff = (oggi - timedelta(days=days)).strftime("%Y-%m-%d")
        # Il confronto parte dal massimo tra il cutoff richiesto e la data minima SACBO
        effective_from = max(requested_cutoff, str(sacbo_min))
    else:
        effective_from = str(sacbo_min)

    effective_to = str(sacbo_max)

    # Se il periodo richiesto è interamente fuori dalla copertura SACBO,
    # restituisci un messaggio chiaro.
    if effective_from > effective_to:
        msg = (
            f"SACBO copre dal {sacbo_min} al {sacbo_max} (ritardo: {lag_days} giorni). "
            f"Il periodo richiesto (ultimi {days} giorni) è fuori dalla copertura SACBO. "
            f"Confronto non eseguibile."
        )
        logger.info(msg)
        return True, msg

    logger.info(
        f"Confronto Radar vs SACBO: periodo {effective_from} -> {effective_to} "
        f"(SACBO copre {sacbo_min} -> {sacbo_max}, ritardo {lag_days} giorni)"
    )

    # Query radar: decolli su Pista 28 nel periodo coperto da SACBO
    sql_radar = """
        SELECT
            CAST(timestamp AS DATE) AS data_effettiva,
            callsign,
            EXTRACT(HOUR FROM timestamp) AS h,
            EXTRACT(MINUTE FROM timestamp) AS m
        FROM nightly_reports
        WHERE pista = 'RWY 28'
          AND direzione_sacbo = 'D'
          AND data_riferimento >= %s
          AND data_riferimento <= %s
          AND is_scheduled = TRUE
          AND timestamp IS NOT NULL
    """
    ok, radar_flights = bgy_db.execute_query(sql_radar, (effective_from, effective_to))
    if not ok:
        logger.error(f"Errore query radar: {radar_flights}")
        return False, f"Errore lettura DB (radar): {radar_flights}"

    sql_sacbo = (
        "SELECT data_riferimento, callsign "
        "FROM sacbo_pista28_authorizations "
        "WHERE data_riferimento BETWEEN %s AND %s"
    )
    ok, sacbo_auth = bgy_db.execute_query(sql_sacbo, (effective_from, effective_to))
    if not ok:
        logger.error(f"Errore query SACBO: {sacbo_auth}")
        return False, f"Errore lettura DB (SACBO): {sacbo_auth}"

    auth_set = set()
    for r in (sacbo_auth or []):
        ds = str(r[0])
        cs = str(r[1]).strip().upper()
        auth_set.add(f"{ds}|{cs}")

    anomalies = []
    for r in (radar_flights or []):
        ds = str(r[0])
        cs = str(r[1]).strip().upper()
        if f"{ds}|{cs}" not in auth_set:
            ora_str = f"{int(r[2]):02d}:{int(r[3]):02d}"
            anomalies.append(f"{ds} - {cs} (ore {ora_str})")

    n_radar = len(radar_flights or [])
    header = (
        f"SACBO copre dal {sacbo_min} al {sacbo_max} (ritardo {lag_days} giorni). "
        f"Periodo confrontato: {effective_from} -> {effective_to}. "
        f"Decolli su Pista 28 nel periodo: {n_radar}."
    )

    if anomalies:
        msg = (
            f"{header} Trovati {len(anomalies)} decolli non autorizzati:\n"
            + "\n".join(anomalies[:10])
        )
        if len(anomalies) > 10:
            msg += f"\n... e altri {len(anomalies) - 10}."
        logger.warning(msg)
        return False, msg
    else:
        msg = f"{header} Nessuna anomalia: tutti i decolli sono autorizzati."
        logger.info(msg)
        return True, msg


if __name__ == "__main__":
    flights = fetch_and_parse()
    save_to_db(flights)
    ok, msg = compare_radar_vs_sacbo()
    print(f"{'OK' if ok else 'ANOMALIA'}: {msg}")
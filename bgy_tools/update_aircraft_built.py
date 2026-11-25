"""
bgy_tools/update_aircraft_built.py
Aggiornamento deterministico di aircraft_icao24_db:
- Fase 1: Recupero anno di costruzione certificato (built) da cache, OpenSky CSV, tar1090-db e ADSBExchange basic-ac-db.json.gz
- Fase 2: Completamento anagrafico gratuito via api.adsbdb.com (registration, operator, typecode)

Uso:
    py -3.12 -m bgy_tools.update_aircraft_built            # dry-run
    py -3.12 -m bgy_tools.update_aircraft_built --apply    # applica su PostgreSQL e salva cache
"""
import os
import sys
import csv
import gzip
import json
import time
import requests

sys.path.insert(0, os.getcwd())
from bgy_core import bgy_db

CACHE_PATH = "bgy_data/aircraft_built_cache.json"
CURRENT_YEAR = 2026


def load_cache():
    if os.path.exists(CACHE_PATH):
        try:
            with open(CACHE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_cache(cache):
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    with open(CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)


def salva_anno_db(icao24, anno, source, cache):
    ic = icao24.strip().lower()
    bgy_db.execute_query(
        "UPDATE aircraft_icao24_db SET built = %s WHERE LOWER(icao24) = %s",
        (anno, ic), fetch=False
    )
    try:
        bgy_db.execute_query(
            """INSERT INTO aircraft_hexdb (icao24, built, source, fetched_at)
               VALUES (%s, %s, %s, NOW())
               ON CONFLICT (icao24) DO UPDATE SET built = EXCLUDED.built, source = EXCLUDED.source, fetched_at = NOW()""",
            (ic, anno, source), fetch=False
        )
    except Exception:
        pass
    cache[ic] = {"built": anno, "source": source, "ts": time.strftime("%Y-%m-%d %H:%M:%S")}


def fase1_built_certificati(apply, cache):
    ok, rows = bgy_db.execute_query("SELECT icao24 FROM aircraft_icao24_db WHERE built IS NULL OR built = 0")
    missing = {r[0].strip().lower() for r in rows if r and r[0]} if ok else set()
    print(f"[Fase 1] Aeromobili senza built nel DB: {len(missing)}")

    hits = {}
    for ic in list(missing):
        if ic in cache and cache[ic].get("built"):
            hits[ic] = (int(cache[ic]["built"]), cache[ic].get("source", "cache"))

    # 1A. OpenSky CSV locale
    if os.path.exists("bgy_data/bgy_assets/aircraftDatabase.csv"):
        with open("bgy_data/bgy_assets/aircraftDatabase.csv", "r", encoding="utf-8", errors="ignore") as f:
            for row in csv.DictReader(f):
                ic = (row.get("icao24") or "").strip().lower()
                b = (row.get("built") or "").strip()
                if ic in missing and ic not in hits and len(b) >= 4 and b[:4].isdigit():
                    y = int(b[:4])
                    if 1950 <= y <= CURRENT_YEAR:
                        hits[ic] = (y, "opensky_csv")

    # 1B. tar1090-db
    try:
        r = requests.get("https://github.com/wiedehopf/tar1090-db/raw/csv/aircraft.csv.gz", timeout=45)
        if r.status_code == 200:
            raw_csv = gzip.decompress(r.content).decode("utf-8", errors="ignore")
            for line in raw_csv.splitlines():
                parts = line.split(";")
                if len(parts) >= 2:
                    ic = parts[0].strip().lower()
                    if ic in missing and ic not in hits:
                        for p in parts[1:]:
                            pc = p.strip().strip('"')
                            if len(pc) >= 4 and pc[:4].isdigit() and 1950 <= int(pc[:4]) <= CURRENT_YEAR:
                                hits[ic] = (int(pc[:4]), "tar1090_db")
                                break
    except Exception as e:
        print(f"  Avviso tar1090-db: {e}")

    # 1C. ADSBExchange basic-ac-db.json.gz
    try:
        r = requests.get("https://downloads.adsbexchange.com/downloads/basic-ac-db.json.gz", timeout=60)
        if r.status_code == 200:
            raw = gzip.decompress(r.content).decode("utf-8", errors="ignore")
            for line in raw.splitlines():
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                    ic = (obj.get("icao") or "").strip().lower()
                    if ic in missing and ic not in hits:
                        y = str(obj.get("year") or obj.get("built") or "").strip()
                        if len(y) >= 4 and y[:4].isdigit() and 1950 <= int(y[:4]) <= CURRENT_YEAR:
                            hits[ic] = (int(y[:4]), "adsbx_basic_db")
                except Exception:
                    pass
    except Exception as e:
        print(f"  Avviso adsbx basic-ac-db: {e}")

    print(f"[Fase 1] Totale anni di costruzione certificati recuperati: {len(hits)}")
    if apply and hits:
        for ic, (anno, src) in hits.items():
            salva_anno_db(ic, anno, src, cache)
        save_cache(cache)
    return len(hits)


def fase2_adsbdb_metadata(apply, limit=400):
    ok, rows = bgy_db.execute_query("""
        SELECT a.icao24, COUNT(h.id) AS voli
        FROM aircraft_icao24_db a
        LEFT JOIN h24_reports h ON LOWER(h.icao24) = LOWER(a.icao24)
        WHERE (a.registration IS NULL OR a.registration = ''
               OR a.operator IS NULL OR a.operator = '' OR a.operator = 'None'
               OR a.typecode IS NULL OR a.typecode = '')
        GROUP BY a.icao24
        ORDER BY voli DESC
        LIMIT %s
    """, (limit,))
    targets = [r[0].strip().lower() for r in rows if r and r[0]] if ok else []
    print(f"[Fase 2] Completamento anagrafico adsbdb.com per {len(targets)} aerei con campi vuoti...")
    ua = {"User-Agent": "LegambienteBergamoOsservatorio/1.0 (+https://www.legambientebergamasca.it/osservatorio/)"}
    updated = 0
    for ic in targets:
        try:
            r = requests.get(f"https://api.adsbdb.com/v0/aircraft/{ic}", headers=ua, timeout=10)
            if r.status_code == 200:
                ac = r.json().get("response", {}).get("aircraft", {})
                reg = (ac.get("registration") or "").strip().upper()
                op = (ac.get("registered_owner") or "").strip()
                tc = (ac.get("icao_type") or "").strip().upper()
                if apply and (reg or op or tc):
                    bgy_db.execute_query(
                        """UPDATE aircraft_icao24_db
                           SET registration = COALESCE(NULLIF(%s, ''), registration),
                               operator = COALESCE(NULLIF(%s, ''), NULLIF(operator, 'None')),
                               typecode = COALESCE(NULLIF(%s, ''), typecode)
                           WHERE LOWER(icao24) = %s""",
                        (reg, op, tc, ic), fetch=False
                    )
                    updated += 1
        except Exception:
            pass
        time.sleep(0.12)
    print(f"[Fase 2] Completati {updated} profili anagrafici.")


def main():
    apply = "--apply" in sys.argv
    cache = load_cache()
    print("=" * 70)
    print(f"AGGIORNAMENTO ANAGRAFICA E BUILT FLOTTA ({'APPLY' if apply else 'DRY-RUN'})")
    print("=" * 70)
    fase1_built_certificati(apply, cache)
    fase2_adsbdb_metadata(apply, limit=400 if apply else 15)
    print("=" * 70)


if __name__ == "__main__":
    main()
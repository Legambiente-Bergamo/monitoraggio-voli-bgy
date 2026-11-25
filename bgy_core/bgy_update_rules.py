"""
bgy_core/bgy_update_rules.py - Arricchimento dati da regole JSON.
Versione 2.7.5

Novità v2.7.5 (10/11/2026):
- Aggiunte le variabili globali _PRIVATE_AIRLINES, _MILITARY_AIRLINES, _PARENT_COMPANY.
- load_rules() carica queste mappe da bgy_db.
- get_airline() restituisce "Privato (...)" o "Militare (...)" se il prefisso è mappato.
- Nuova funzione get_parent_company().

Novità v2.7.2: fix strutturale stile callsign.
"""
import os
import re
import requests
from datetime import datetime
from bgy_core.bgy_logger import get_logger
from bgy_core.bgy_config_manager import config_manager
from bgy_core.bgy_paths import DATA_DIR

logger = get_logger("UpdateRules")

_AIRLINES = {}
_COUNTRIES = {}
_AIRCRAFT_MODELS = {}
_CARGO_AIRLINES = {}
_CHARTER_AIRLINES = {}
_IATA_TO_ICAO = {}
_SEATS = {}
_LOAD_FACTORS = {}
_DEFAULT_LOAD_FACTOR = 0.85
_NOISE_STATIONS = {}
_NOISE_CURVES = {}
_DEFAULT_NOISE_CURVES = {}
_CALLSIGN_OVERRIDES = {}
_PRIVATE_AIRLINES = {}
_MILITARY_AIRLINES = {}
_PARENT_COMPANY = {}

_OPENFLIGHTS_DATA = {}
_OPENFLIGHTS_LOADED = False

PLACEHOLDER_PREFIX = 'Compagnia '
PLACEHOLDER_VALUES = {'N/D', 'Non identificato', ''}


def _load_callsign_overrides_from_db():
    try:
        from bgy_core import bgy_db
        if not bgy_db.is_enabled():
            return {}
        ok, rows = bgy_db.execute_query(
            "SELECT callsign, categoria, nome_compagnia "
            "FROM callsign_classifications"
        )
        if not ok:
            return {}
        result = {}
        for cs, cat, nome in rows or []:
            if cs:
                result[cs.strip().upper()] = {
                    'categoria': (cat or '').strip(),
                    'nome_compagnia': (nome or '').strip(),
                }
        return result
    except Exception as e:
        logger.warning(f"Impossibile caricare callsign_classifications: {e}")
        return {}


def _load_airline_extras_from_db():
    """Carica parent_company, private e military da airlines."""
    global _PARENT_COMPANY, _PRIVATE_AIRLINES, _MILITARY_AIRLINES
    try:
        from bgy_core import bgy_db
        if not bgy_db.is_enabled():
            return
        # Parent company
        ok, rows = bgy_db.execute_query("SELECT code, parent_company FROM airlines WHERE parent_company IS NOT NULL")
        if ok and rows:
            for code, parent in rows:
                _PARENT_COMPANY[code] = parent
        # Private
        ok, rows = bgy_db.execute_query("SELECT code, name FROM airlines WHERE is_private = TRUE")
        if ok and rows:
            for code, name in rows:
                _PRIVATE_AIRLINES[code] = name
        # Military
        ok, rows = bgy_db.execute_query("SELECT code, name FROM airlines WHERE is_military = TRUE")
        if ok and rows:
            for code, name in rows:
                _MILITARY_AIRLINES[code] = name
    except Exception as e:
        logger.warning(f"Impossibile caricare airline extras: {e}")


_CALLSIGN_AIRLINE_PATTERNS = {}

def _load_callsign_airline_patterns_from_db():
    try:
        from bgy_core import bgy_db
        if not bgy_db.is_enabled():
            return {}
        ok, rows = bgy_db.execute_query("SELECT pattern, airline_iata FROM callsign_airline_patterns")
        if not ok:
            return {}
        return {str(p).strip().upper(): str(i).strip().upper() for p, i in (rows or []) if p and i}
    except Exception as e:
        logger.warning(f"Impossibile caricare callsign_airline_patterns: {e}")
        return {}

def _resolve_airline_pattern(cs):
    if not cs or not _CALLSIGN_AIRLINE_PATTERNS:
        return None
    for pat, iata in sorted(_CALLSIGN_AIRLINE_PATTERNS.items(), key=lambda x: -len(x[0])):
        if cs.startswith(pat) and len(cs) > len(pat):
            return iata
    return None
def load_rules():
    """Ricarica le regole da config_manager e ripopola le cache locali."""
    global _AIRLINES, _COUNTRIES, _AIRCRAFT_MODELS, _CARGO_AIRLINES, _CHARTER_AIRLINES, _IATA_TO_ICAO
    global _SEATS, _LOAD_FACTORS, _DEFAULT_LOAD_FACTOR
    global _NOISE_STATIONS, _NOISE_CURVES, _DEFAULT_NOISE_CURVES
    global _CALLSIGN_OVERRIDES, _CALLSIGN_AIRLINE_PATTERNS

    raw_airlines = dict(config_manager.get_airlines())

    _IATA_TO_ICAO = raw_airlines.pop("_iata_to_icao", {})
    _CARGO_AIRLINES = raw_airlines.pop("_cargo_airlines", {})
    _CHARTER_AIRLINES = raw_airlines.pop("_charter_airlines", {})
    _AIRLINES = raw_airlines

    _COUNTRIES = dict(config_manager.get_countries())

    raw_models = dict(config_manager.get_aircraft_models())
    _SEATS = raw_models.pop("_seats", {})
    lf_data = raw_models.pop("_load_factors", {})
    _DEFAULT_LOAD_FACTOR = lf_data.pop("_default", 0.85)
    _LOAD_FACTORS = lf_data
    _AIRCRAFT_MODELS = raw_models

    raw_noise = dict(config_manager.get_noise_impact())
    _NOISE_STATIONS = raw_noise.pop("_stations", {})
    curves_data = raw_noise.pop("_curves", {})
    _DEFAULT_NOISE_CURVES = curves_data.pop("_default", {})
    _NOISE_CURVES = curves_data

    _CALLSIGN_OVERRIDES = _load_callsign_overrides_from_db()
    _CALLSIGN_AIRLINE_PATTERNS = _load_callsign_airline_patterns_from_db()
    _load_airline_extras_from_db()

    logger.info(
        f"📚 Regole caricate: {len(_AIRLINES)} compagnie, "
        f"{len(_COUNTRIES)} destinazioni, "
        f"{len(_AIRCRAFT_MODELS)} modelli, "
        f"{len(_IATA_TO_ICAO)} conversioni IATA->ICAO, "
        f"{len(_CARGO_AIRLINES)} cargo, "
        f"{len(_CHARTER_AIRLINES)} charter, "
        f"{len(_SEATS)} posti, "
        f"{len(_LOAD_FACTORS)} load factors, "
        f"{len(_NOISE_STATIONS)} centraline, "
        f"{len(_NOISE_CURVES)} curve NPD, "
        f"{len(_CALLSIGN_OVERRIDES)} override callsign, "
        f"{len(_PRIVATE_AIRLINES)} privati, "
        f"{len(_MILITARY_AIRLINES)} militari, "
        f"{len(_PARENT_COMPANY)} gruppi"
    )


def reload_rules():
    config_manager.reload_rules()
    load_rules()
    logger.info("🔄 Regole ricaricate")


# -----------------------------------------------------------------------------
# VALIDAZIONE NOME COMPAGNIA
# -----------------------------------------------------------------------------

def _is_valid_airline_name(name):
    if not name or not isinstance(name, str):
        return False
    if name in PLACEHOLDER_VALUES:
        return False
    if name.startswith(PLACEHOLDER_PREFIX):
        return False
    return True


def _is_placeholder(name):
    if not name or not isinstance(name, str):
        return True
    if name in PLACEHOLDER_VALUES:
        return True
    if name.startswith(PLACEHOLDER_PREFIX):
        return True
    return False


# -----------------------------------------------------------------------------
# STILE CALLSIGN (v2.7.2)
# -----------------------------------------------------------------------------

_CALLSIGN_SENTINELS = {"UNKNOWN", "UNK", "N/D", "ND", "N.A.", "NA", "", "-"}
_CALLSIGN_RE = re.compile(r"^[A-Z]{3}\d")        # ICAO-style: 3 lettere + cifra
_CALLSIGN_RE_IATA = re.compile(r"^[A-Z0-9]{2}\d")  # IATA-style: 2 caratteri + cifra


def _is_valid_callsign(cs):
    # True solo per callsign con forma plausibile (es. RYR1234, AZA456)
    if not cs or cs in _CALLSIGN_SENTINELS:
        return False
    return bool(_CALLSIGN_RE.match(cs) or _CALLSIGN_RE_IATA.match(cs))


def _callsign_prefix_order(cs):
    """
    Determina l'ordine di ricerca dei prefissi in base allo stile del callsign.
    """
    if not cs:
        return (), ""
    if len(cs) < 2:
        return (cs,), cs
    if len(cs) < 3:
        return (cs[:2],), cs[:2]

    if cs[2].isdigit():
        # IATA-style
        return (cs[:2], cs[:3]), cs[:2]
    # ICAO-style
    return (cs[:3], cs[:2]), cs[:3]


# -----------------------------------------------------------------------------
# CLASSIFICAZIONE UNIFICATA
# -----------------------------------------------------------------------------

def classify_callsign(callsign):
    """
    Classifica un callsign in modo deterministico e indipendente dalla fonte.
    """
    if not callsign or not isinstance(callsign, str):
        return 'Non classificato', None
    cs = callsign.strip().upper()
    if not cs:
        return 'Non classificato', None

    if cs in _CALLSIGN_OVERRIDES:
        ov = _CALLSIGN_OVERRIDES[cs]
        return ov['categoria'], (ov['nome_compagnia'] or None)

    is_c, cargo_name = is_cargo_flight(cs)
    if is_c:
        return 'Cargo', cargo_name

    is_ch, chart_name = is_charter_flight(cs)
    if is_ch:
        return 'Charter', chart_name

    # v2.7.6: marche di immatricolazione (velivoli privati, business aviation)
    if _is_registration(cs):
        return 'Privato', 'Privato'

    mapped_iata_cc = _resolve_airline_pattern(cs)
    if mapped_iata_cc:
        if mapped_iata_cc in _CARGO_AIRLINES:
            return 'Cargo', _CARGO_AIRLINES[mapped_iata_cc]
        if mapped_iata_cc in _CHARTER_AIRLINES:
            return 'Charter', _CHARTER_AIRLINES[mapped_iata_cc]

    airline_name = get_airline(cs)
    # v2.7.7: riconosci i nomi che iniziano con "Privato (" o "Militare ("
    if airline_name.startswith("Privato"):
        return 'Privato', airline_name
    if airline_name.startswith("Militare"):
        return 'Militare', airline_name
    if _is_valid_airline_name(airline_name):
        return 'Passeggeri', airline_name

    return 'Non classificato', None


# -----------------------------------------------------------------------------
# CONVERSIONE IATA <-> ICAO
# -----------------------------------------------------------------------------

def iata_to_icao_prefix(iata_code):
    if not iata_code or not isinstance(iata_code, str):
        return None
    code = iata_code.strip().upper()
    if not code:
        return None
    return _IATA_TO_ICAO.get(code)


def get_iata_to_icao_map():
    return dict(_IATA_TO_ICAO)


# -----------------------------------------------------------------------------
# OPENFLIGHTS
# -----------------------------------------------------------------------------

def _get_openflights_config():
    cfg = config_manager.get_data_config()
    of_cfg = cfg.get("openflights", {})
    return {
        "enabled": of_cfg.get("enabled", True),
        "url": of_cfg.get("url",
                          "https://raw.githubusercontent.com/jpatokal/openflights/master/data/airlines.dat"),
        "cache_file": of_cfg.get("cache_file", "airlines.dat"),
        "update_interval_days": int(of_cfg.get("update_interval_days", 7)),
        "http_timeout": int(of_cfg.get("http_timeout", 30)),
    }


def _get_openflights_path():
    cfg = _get_openflights_config()
    assets_dir = os.path.join(DATA_DIR, "bgy_assets")
    os.makedirs(assets_dir, exist_ok=True)
    return os.path.join(assets_dir, cfg["cache_file"])


def _download_openflights():
    cfg = _get_openflights_config()
    if not cfg["enabled"]:
        return False

    path = _get_openflights_path()

    if os.path.exists(path):
        mtime = datetime.fromtimestamp(os.path.getmtime(path))
        age_days = (datetime.now() - mtime).days
        if age_days < cfg["update_interval_days"]:
            logger.info(f"📦 OpenFlights cache aggiornata ({age_days} giorni)")
            return True

    try:
        logger.info("📥 Download OpenFlights airlines.dat...")
        resp = requests.get(cfg["url"], timeout=cfg["http_timeout"])
        if resp.status_code != 200:
            logger.error(f"❌ OpenFlights HTTP {resp.status_code}")
            return False
        with open(path, "w", encoding="utf-8") as f:
            f.write(resp.text)
        logger.info(f"💾 OpenFlights salvato: {path}")
        return True
    except Exception as e:
        logger.error(f"❌ Errore download OpenFlights: {e}")
        return False


def _load_openflights():
    global _OPENFLIGHTS_DATA, _OPENFLIGHTS_LOADED

    if _OPENFLIGHTS_LOADED:
        return

    path = _get_openflights_path()
    if not os.path.exists(path):
        if not _download_openflights():
            _OPENFLIGHTS_LOADED = True
            return

    try:
        import csv
        with open(path, "r", encoding="utf-8") as f:
            reader = csv.reader(f)
            for row in reader:
                if len(row) < 6:
                    continue
                name, iata, icao = row[1].strip(), row[3].strip().upper(), row[4].strip().upper()
                active = (row[7].strip().upper() if len(row) > 7 else "Y") == "Y"
                if not name:
                    continue
                if icao and len(icao) == 3 and icao.isalpha() and (active or icao not in _OPENFLIGHTS_DATA):
                    _OPENFLIGHTS_DATA[icao] = name
                if iata and len(iata) == 2 and iata.isalnum() and (active or iata not in _OPENFLIGHTS_DATA):
                    _OPENFLIGHTS_DATA[iata] = name
        _OPENFLIGHTS_DATA.update({"KLJ": "KlasJet", "KJ": "KlasJet", "FHM": "Freebird Airlines Europe", "FYL": "Flying Group", "JFA": "Jetfly Aviation", "ENF": "ENAV", "EUW": "European Flight Service"})
        logger.info(f"📚 OpenFlights: {len(_OPENFLIGHTS_DATA)} compagnie caricate")
    except Exception as e:
        logger.error(f"❌ Errore parsing OpenFlights: {e}")

    _OPENFLIGHTS_LOADED = True


def lookup_openflights(icao_code):
    if not icao_code or not isinstance(icao_code, str):
        return None
    _load_openflights()
    code = icao_code.strip().upper()
    return _OPENFLIGHTS_DATA.get(code)


def refresh_openflights():
    global _OPENFLIGHTS_LOADED, _OPENFLIGHTS_DATA
    _OPENFLIGHTS_LOADED = False
    _OPENFLIGHTS_DATA = {}
    ok = _download_openflights()
    if ok:
        _load_openflights()
    return ok


# -----------------------------------------------------------------------------
# IATA / ICAO
# -----------------------------------------------------------------------------

def iata_to_icao(iata_code):
    if not iata_code or not isinstance(iata_code, str):
        return None
    code = iata_code.strip().upper()
    return _IATA_TO_ICAO.get(code)


def extract_callsign_prefix(callsign, length=2):
    if not callsign or not isinstance(callsign, str):
        return ""
    s = callsign.strip().upper().replace(" ", "")
    if len(s) < length:
        return ""
    prefix = s[:length]
    if not any(c.isalpha() for c in prefix):
        return ""
    if not all(c.isalnum() for c in prefix):
        return ""
    return prefix


# -----------------------------------------------------------------------------
# AIRLINE (v2.7.5 — con privati/militari e parent_company)
# -----------------------------------------------------------------------------

def get_parent_company(callsign):
    """Restituisce il gruppo di appartenenza per un callsign."""
    if not callsign or not isinstance(callsign, str):
        return None
    cs = callsign.strip().upper().replace(" ", "")
    if not cs:
        return None
    for prefix_len in (3, 2):
        if len(cs) > prefix_len:
            prefix = cs[:prefix_len]
            if prefix in _PARENT_COMPANY:
                return _PARENT_COMPANY[prefix]
    return None



# -----------------------------------------------------------------------------
# MARCHE DI IMMATRICOLAZIONE (v2.7.6)
# -----------------------------------------------------------------------------
# Pattern per riconoscere le marche di immatricolazione (velivoli privati,
# business aviation) che non sono compagnie aeree.
# Esempi: N298W (US), HB-SHE (CH), OE-GTR (AT), CS-5780 (PT), T7-BSG (SM), ZK-IGM (NZ).
# Nota: T7 e ZK sono gestiti anche come prefissi in _PRIVATE_AIRLINES (DB).

_REGISTRATION_PATTERNS = [
    r'^N\d',
    r'^I[A-Z]{4}$',
    r'^D[A-Z]{4}$',
    r'^F[A-Z]{4}$',
    r'^G[A-Z]{4}$',
    r'^M[A-Z]{4}$',
    r'^2[A-Z]{4}$',
    r'^V[PQ][A-Z0-9]{3}$',
    r'^HB[A-Z0-9]',
    r'^OE[A-Z0-9]',
    r'^CS[A-Z0-9]',
    r'^T7[A-Z0-9]',
    r'^ZK[A-Z0-9]',
    r'^(PH|OO|EC|YL|ES|LY|SP|OK|OM|HA|YR|LZ|9H)[A-Z]{3}$',
]


def _is_registration(callsign):
    """True se il callsign ? una marca di immatricolazione, non una compagnia."""
    cs = str(callsign).strip().upper()
    for pattern in _REGISTRATION_PATTERNS:
        if re.match(pattern, cs):
            return True
    return False


def get_airline(callsign):
    """
    Ritorna il nome della compagnia per un callsign.
    """
    if not callsign or not isinstance(callsign, str):
        return "N/D"
    cs = callsign.strip().upper().replace(" ", "")
    if not cs:
        return "N/D"

    # Controlla se è un volo privato o militare
    if _is_registration(cs):
        return "Privato"

    for prefix_len in (3, 2):
        if len(cs) > prefix_len:
            prefix = cs[:prefix_len]
            if prefix in _MILITARY_AIRLINES:
                return f"Militare ({_MILITARY_AIRLINES[prefix]})"
            if prefix in _PRIVATE_AIRLINES:
                p_name = str(_PRIVATE_AIRLINES[prefix] or "").strip()
                return "Privato" if (not p_name or p_name.lower() == "privato") else f"Privato ({p_name})"

    mapped_iata = _resolve_airline_pattern(cs)
    if mapped_iata:
        mapped_name = _AIRLINES.get(mapped_iata) or _CARGO_AIRLINES.get(mapped_iata) or _CHARTER_AIRLINES.get(mapped_iata)
        if mapped_name and not _is_placeholder(mapped_name):
            return mapped_name

    search_order, primary_prefix = _callsign_prefix_order(cs)

    # 1. Cerca nomi "veri" in _AIRLINES (skippa placeholder)
    for prefix in search_order:
        name = _AIRLINES.get(prefix)
        if name and not _is_placeholder(name):
            return name

    # 2. Cerca in cargo
    for prefix in search_order:
        name = _CARGO_AIRLINES.get(prefix)
        if name:
            return name

    # 3. Cerca in charter
    for prefix in search_order:
        name = _CHARTER_AIRLINES.get(prefix)
        if name:
            return name

    # 4a. OpenFlights solo per callsign con forma valida
    if not _is_valid_callsign(cs):
        return "Non identificato"

    # 4. OpenFlights (ICAO + IATA) su tutti i candidati prima di qualsiasi placeholder
    candidates = list(search_order)
    if len(primary_prefix) == 2 and _IATA_TO_ICAO.get(primary_prefix):
        candidates.insert(0, _IATA_TO_ICAO[primary_prefix])
    for cand in candidates:
        of_name = lookup_openflights(cand)
        if of_name:
            logger.info(f"?? OpenFlights: {primary_prefix} ({cand}) -> {of_name}")
            if config_manager.add_airline(primary_prefix, of_name):
                _AIRLINES[primary_prefix] = of_name
            return of_name

    # 5. Diagnostica in memoria senza salvare placeholder nel DB
    return f"Compagnia {primary_prefix}"


# -----------------------------------------------------------------------------
# CARGO / CHARTER (v2.7.2 — stile-dipendente)
# -----------------------------------------------------------------------------

def is_cargo_flight(callsign):
    if not callsign or not isinstance(callsign, str):
        return False, None
    cs = callsign.strip().upper().replace(" ", "")
    if not cs:
        return False, None
    search_order, _ = _callsign_prefix_order(cs)
    for prefix in search_order:
        if prefix in _CARGO_AIRLINES:
            return True, _CARGO_AIRLINES[prefix]
    return False, None


def is_charter_flight(callsign):
    if not callsign or not isinstance(callsign, str):
        return False, None
    cs = callsign.strip().upper().replace(" ", "")
    if not cs:
        return False, None
    search_order, _ = _callsign_prefix_order(cs)
    for prefix in search_order:
        if prefix in _CHARTER_AIRLINES:
            return True, _CHARTER_AIRLINES[prefix]
    return False, None


# -----------------------------------------------------------------------------
# COUNTRY
# -----------------------------------------------------------------------------

def get_country(destination):
    if not destination or not isinstance(destination, str):
        return "N/D"
    dest_clean = destination.strip()
    dest_upper = dest_clean.upper()
    if dest_clean in _COUNTRIES:
        return _COUNTRIES[dest_clean]
    if dest_upper in _COUNTRIES:
        return _COUNTRIES[dest_upper]
    for key, val in _COUNTRIES.items():
        if key.upper() == dest_upper:
            return val
    for key, val in _COUNTRIES.items():
        if len(key) >= 4:
            if key in dest_upper or dest_upper in key.upper():
                return val
    if config_manager.add_destination(dest_upper, "DA CLASSIFICARE"):
        _COUNTRIES[dest_upper] = "DA CLASSIFICARE"
    return "DA CLASSIFICARE"


# -----------------------------------------------------------------------------
# AIRCRAFT MODEL
# -----------------------------------------------------------------------------

_ICAO24_MODEL_CACHE = None

def _get_icao24_model_map():
    global _ICAO24_MODEL_CACHE
    if _ICAO24_MODEL_CACHE is None:
        try:
            from bgy_core import bgy_db
            ok, rows = bgy_db.execute_query(
                "SELECT LOWER(TRIM(icao24)), model FROM aircraft_icao24_db WHERE model IS NOT NULL AND model NOT IN ('', 'N/D')"
            )
            _ICAO24_MODEL_CACHE = {r[0]: r[1] for r in rows} if ok and rows else {}
        except Exception:
            _ICAO24_MODEL_CACHE = {}
    return _ICAO24_MODEL_CACHE

def get_aircraft_model(callsign, icao24=None):
    if icao24 and isinstance(icao24, str):
        ic = icao24.strip().lower()
        m = _get_icao24_model_map().get(ic)
        if m:
            return m
    if not callsign or not isinstance(callsign, str):
        return "N/D"
    cs = callsign.strip().upper()
    for prefix in (cs[:3], cs[:2]):
        if prefix in _AIRCRAFT_MODELS:
            return _AIRCRAFT_MODELS[prefix]
    return "N/D"


# -----------------------------------------------------------------------------
# PAX
# -----------------------------------------------------------------------------

def get_seats(model):
    if not model or model == "N/D":
        return 0
    data = _SEATS.get(model, {})
    return data.get("posti_default", 0)


def get_load_factor(airline_code):
    if not airline_code:
        return _DEFAULT_LOAD_FACTOR
    return _LOAD_FACTORS.get(airline_code, _DEFAULT_LOAD_FACTOR)


def estimate_passengers(model, airline_code):
    seats = get_seats(model)
    lf = get_load_factor(airline_code)
    pax = int(seats * lf)
    return pax, seats, round(lf, 3)


# -----------------------------------------------------------------------------
# NOISE
# -----------------------------------------------------------------------------

def get_noise_stations():
    return _NOISE_STATIONS


def get_noise_curves(model):
    return _NOISE_CURVES.get(model, _DEFAULT_NOISE_CURVES)


# -----------------------------------------------------------------------------
# INIT
# -----------------------------------------------------------------------------

load_rules()

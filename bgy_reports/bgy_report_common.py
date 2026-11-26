import re
"""
bgy_reports/bgy_report_common.py - Logica condivisa per i report notturni e H24.
Versione 1.3.1

Novita v1.3.1 (22/10/2026):
- File ricostruito dopo corruzione (BUG-08): il file era stato sovrascritto
  con il contenuto di bgy_core/bgy_db.py, perdendo ogni logica di pista.
- propagate_runway_in_session: first-for-D / last-for-A (RADAR-14),
  fallback icao24 per callsign UNKNOWN (RADAR-14b), soglia distanza da
  config (RADAR-14c, default 7 km).
- fill_unknown_runways_geometric: fallback geometrico (RADAR-07),
  track 70-170 deg -> RWY 10, 190-290 deg -> RWY 28, distanza 2-5 km.
- Tracciamento pista_fonte: 'radar_diretto' | 'propagato' | 'geometrico' | 'N/D'
  (DATA-32).

Novita v1.3.0 (21/10/2026, DATA-32 - PERDUTA per corruzione):
- Aggiunto tracciamento pista_fonte.
"""
import pandas as pd

from bgy_core.bgy_logger import get_logger
from bgy_core.bgy_config_manager import config_manager

logger = get_logger("ReportCommon")

# ---------------------------------------------------------------------------
# Costanti
# ---------------------------------------------------------------------------
VALID_RUNWAYS = ('RWY 28', 'RWY 10')

PISTA_FONTE_RADAR = 'radar_diretto'
PISTA_FONTE_PROPAGATO = 'propagato'
PISTA_FONTE_GEOMETRICO = 'geometrico'
PISTA_FONTE_ND = 'N/D'

# Soglie geometriche (RADAR-07)
GEOMETRIC_MIN_DISTANCE_KM = 2.0
GEOMETRIC_MAX_DISTANCE_KM = 5.0
GEOMETRIC_RWY10_TRACK = (70, 170)
GEOMETRIC_RWY28_TRACK = (190, 290)

# Soglia quota per record "validi" (RADAR-16: aerei in volo, non in rullaggio)
MAX_QUOTA_VALID_FT = 2000

UNKNOWN_CALLSIGNS = ('', 'UNKNOWN', 'NAN', 'NONE', 'N/D', 'NA', 'N.A.')


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------
def _cfg_scanner_radar():
    try:
        return config_manager.get_scanner_radar_config() or {}
    except Exception:
        return {}


def _safe_float(value, default=None):
    if value is None:
        return default
    try:
        if pd.isna(value):
            return default
        return float(value)
    except (ValueError, TypeError):
        return default


def _safe_str(value, default=''):
    if value is None:
        return default
    try:
        if pd.isna(value):
            return default
    except (TypeError, ValueError):
        pass
    s = str(value).strip()
    return s if s else default


def _normalize_callsign(cs):
    if not cs:
        return ''
    try:
        if pd.isna(cs):
            return ''
    except (TypeError, ValueError):
        pass
    return str(cs).strip().upper()


def _is_unknown_callsign(cs):
    return _normalize_callsign(cs) in UNKNOWN_CALLSIGNS


def _is_valid_pista(pista):
    return _safe_str(pista).strip() in VALID_RUNWAYS


def _phase_to_dir(fase):
    f = _safe_str(fase).strip()
    if f == 'Decollo':
        return 'D'
    if f in ('Atterraggio', 'Avvicinamento'):
        return 'A'
    return ''


def _is_valid_radar_record(row, max_distance_km):
    """
    Un record è "valido" per la propagazione se:
      - pista già assegnata e in VALID_RUNWAYS
      - quota < MAX_QUOTA_VALID_FT (esclude aerei in rullaggio)
      - distanza < max_distance_km (esclude aerei troppo lontani)
    """
    if not _is_valid_pista(row.get('pista')):
        return False
    quota = _safe_float(row.get('quota_ft'), None)
    if quota is None or quota >= MAX_QUOTA_VALID_FT:
        return False
    dist = _safe_float(row.get('distanza_km'), None)
    if dist is None or dist > max_distance_km:
        return False
    return True


# ---------------------------------------------------------------------------
# RADAR-14: propagazione pista per (callsign, direzione)
# ---------------------------------------------------------------------------
def _propagate_by_callsign(df, max_distance_km):
    """
    Per ogni (callsign_normalizzato, direzione):
      - Decollo (D): usa il PRIMO record valido (più allineato alla pista)
      - Atterraggio (A): usa l'ULTIMO record valido (fine pista)
    Propaga la pista ai record del gruppo che non ce l'hanno.
    Ritorna il numero di record propagati.
    """
    propagated = 0
    for (key_val, dir_val), group in df.groupby(['_callsign_norm', '_dir']):
        if not key_val or dir_val not in ('D', 'A'):
            continue
        valid_mask = group.apply(lambda r: _is_valid_radar_record(r, max_distance_km), axis=1)
        valid_idx = group[valid_mask].index
        if len(valid_idx) == 0:
            continue
        try:
            donors = group.loc[valid_idx].copy()
            donors['_ts'] = pd.to_datetime(donors['timestamp'], errors='coerce')
            donors = donors.dropna(subset=['_ts']).sort_values('_ts')
        except Exception:
            continue
        if len(donors) == 0:
            continue
        chosen = donors.iloc[0] if dir_val == 'D' else donors.iloc[-1]
        pista_val = _safe_str(chosen.get('pista')).strip()
        if not _is_valid_pista(pista_val):
            continue
        for idx in group.index:
            if _is_valid_pista(df.at[idx, 'pista']):
                continue
            df.at[idx, 'pista'] = pista_val
            df.at[idx, 'pista_fonte'] = PISTA_FONTE_PROPAGATO
            propagated += 1
    return propagated


# ---------------------------------------------------------------------------
# RADAR-14b: fallback via icao24 per callsign UNKNOWN
# ---------------------------------------------------------------------------
def _propagate_by_icao24(df, max_distance_km):
    """
    Per i record con callsign UNKNOWN (o comunque senza pista dopo il passo 1):
      - costruisce una mappa icao24 -> {D: [donatori], A: [donatori]}
      - per ogni record senza pista, se il suo icao24 ha un donatore
        con la stessa direzione, eredita la pista
    """
    if 'icao24' not in df.columns:
        return 0

    # Costruisci la mappa dei donatori
    mappa = {}
    for idx, row in df.iterrows():
        icao = _safe_str(row.get('icao24')).lower()
        if not icao or icao in ('nan', 'none', 'n/d'):
            continue
        if not _is_valid_pista(row.get('pista')):
            continue
        dir_val = _phase_to_dir(row.get('fase_volo'))
        if dir_val not in ('D', 'A'):
            continue
        mappa.setdefault(icao, {}).setdefault(dir_val, []).append(idx)

    if not mappa:
        return 0

    propagated = 0
    for idx, row in df.iterrows():
        if _is_valid_pista(row.get('pista')):
            continue
        icao = _safe_str(row.get('icao24')).lower()
        if not icao or icao not in mappa:
            continue
        dir_val = _phase_to_dir(row.get('fase_volo'))
        if dir_val not in ('D', 'A'):
            continue
        donor_idxs = mappa[icao].get(dir_val, [])
        if not donor_idxs:
            continue
        try:
            donor_rows = df.loc[donor_idxs].copy()
            donor_rows['_ts'] = pd.to_datetime(donor_rows['timestamp'], errors='coerce')
            donor_rows = donor_rows.dropna(subset=['_ts']).sort_values('_ts')
        except Exception:
            continue
        if len(donor_rows) == 0:
            continue
        chosen = donor_rows.iloc[0] if dir_val == 'D' else donor_rows.iloc[-1]
        pista_val = _safe_str(chosen.get('pista')).strip()
        if not _is_valid_pista(pista_val):
            continue
        df.at[idx, 'pista'] = pista_val
        df.at[idx, 'pista_fonte'] = PISTA_FONTE_PROPAGATO
        propagated += 1
    return propagated


# ---------------------------------------------------------------------------
# API pubblica
# ---------------------------------------------------------------------------
def propagate_runway_in_session(radar_df):
    """
    Propaga la pista dai record radar "validi" a quelli dello stesso
    (callsign, direzione) che non ce l'hanno.

    - Decollo: primo record valido (allineato alla pista)
    - Atterraggio: ultimo record valido (fine pista)
    - Fallback via icao24 per callsign UNKNOWN (RADAR-14b)
    - Soglia distanza da config (RADAR-14c, default 7 km)
    - Traccia pista_fonte: 'radar_diretto' | 'propagato' | 'N/D' (DATA-32)
    """
    if radar_df is None or radar_df.empty:
        return radar_df

    df = radar_df.copy()

    # Assicura colonne minime
    if 'pista' not in df.columns:
        df['pista'] = PISTA_FONTE_ND
    if 'pista_fonte' not in df.columns:
        df['pista_fonte'] = PISTA_FONTE_ND
    if 'callsign' not in df.columns:
        df['callsign'] = ''
    if 'timestamp' not in df.columns:
        df['timestamp'] = ''
    if 'fase_volo' not in df.columns:
        df['fase_volo'] = ''

    # Normalizza pista (solo RWY 10 / RWY 28 validi)
    df['pista'] = df['pista'].apply(
        lambda x: _safe_str(x).strip() if _is_valid_pista(x) else PISTA_FONTE_ND
    )

    # Normalizza pista_fonte
    df['pista_fonte'] = df['pista_fonte'].apply(
        lambda x: _safe_str(x, PISTA_FONTE_ND) or PISTA_FONTE_ND
    )

    # Record con pista valida e fonte non ancora impostata -> radar_diretto
    mask_direct = df['pista'].apply(_is_valid_pista) & (df['pista_fonte'] == PISTA_FONTE_ND)
    df.loc[mask_direct, 'pista_fonte'] = PISTA_FONTE_RADAR

    # Colonne temporanee per il raggruppamento
    df['_dir'] = df['fase_volo'].apply(_phase_to_dir)
    df['_callsign_norm'] = df['callsign'].apply(
        lambda x: '' if _is_unknown_callsign(x) else _normalize_callsign(x)
    )

    cfg = _cfg_scanner_radar()
    max_distance_km = _safe_float(cfg.get('pista_max_distanza_km'), 7.0) or 7.0

    try:
        n1 = _propagate_by_callsign(df, max_distance_km)
        n2 = _propagate_by_icao24(df, max_distance_km)
        if n1 or n2:
            logger.info(
                f"🛬 Pista propagata: {n1} via callsign, {n2} via icao24 "
                f"(soglia {max_distance_km:.1f} km)"
            )
    finally:
        df.drop(columns=['_dir', '_callsign_norm'], inplace=True, errors='ignore')

    return df


def fill_unknown_runways_geometric(radar_df):
    """
    RADAR-07: fallback geometrico per i record rimasti con pista N/D.
    Condizioni: distanza tra 2 e 5 km, rotta valida.
      - Track 70-170°  -> RWY 10
      - Track 190-290° -> RWY 28
      - Altri track    -> resta N/D (principio: meglio N/D che falso)
    Imposta pista_fonte = 'geometrico' sui record dedotti.
    """
    if radar_df is None or radar_df.empty:
        return radar_df

    df = radar_df.copy()
    if 'pista' not in df.columns:
        df['pista'] = PISTA_FONTE_ND
    if 'pista_fonte' not in df.columns:
        df['pista_fonte'] = PISTA_FONTE_ND
    if 'rotta_deg' not in df.columns:
        df['rotta_deg'] = None
    if 'distanza_km' not in df.columns:
        df['distanza_km'] = None

    n_filled = 0
    for idx, row in df.iterrows():
        if _is_valid_pista(row.get('pista')):
            continue
        dist = _safe_float(row.get('distanza_km'), None)
        if dist is None or dist < GEOMETRIC_MIN_DISTANCE_KM or dist > GEOMETRIC_MAX_DISTANCE_KM:
            continue
        track = _safe_float(row.get('rotta_deg'), None)
        if track is None:
            continue
        track = track % 360.0
        pista_new = None
        if GEOMETRIC_RWY10_TRACK[0] <= track <= GEOMETRIC_RWY10_TRACK[1]:
            pista_new = 'RWY 10'
        elif GEOMETRIC_RWY28_TRACK[0] <= track <= GEOMETRIC_RWY28_TRACK[1]:
            pista_new = 'RWY 28'
        if pista_new:
            df.at[idx, 'pista'] = pista_new
            df.at[idx, 'pista_fonte'] = PISTA_FONTE_GEOMETRICO
            n_filled += 1

    if n_filled:
        logger.info(f"🛬 Pista assegnata geometricamente: {n_filled} record")
    return df


__all__ = [
    'propagate_runway_in_session',
    'fill_unknown_runways_geometric',
    'VALID_RUNWAYS',
    'PISTA_FONTE_RADAR',
    'PISTA_FONTE_PROPAGATO',
    'PISTA_FONTE_GEOMETRICO',
    'PISTA_FONTE_ND',
    'fill_unknown_icao24_turnaround',
]

def _extract_airline_prefix_common(cs):
    if not cs or pd.isna(cs):
        return ""
    s = str(cs).strip().upper()
    m_iata = re.match(r'^([A-Z]{2}|\d[A-Z]|[A-Z]\d)\d+', s)
    if m_iata:
        return m_iata.group(1)
    m_icao = re.match(r'^([A-Z]{3})\d+', s)
    if m_icao:
        return m_icao.group(1)
    return s[:2]


def _clean_icao24_common(val):
    if val is None or pd.isna(val):
        return ""
    s = str(val).strip().lower()
    return "" if s in ("", "nan", "none", "n/d", "null") else s


def fill_unknown_icao24_turnaround(df):
    """
    Recupera l'icao24 per i decolli scheduled N/D tramite turnaround stretto (20-55 min),
    richiedendo stesso prefisso compagnia, stessa controparte aeroportuale, unicit?
    del candidato e assenza di collisioni (+/- 120 min) su altri decolli.
    """
    if df.empty:
        return df
    df = df.copy()

    if 'icao24' not in df.columns:
        df['icao24'] = ''

    if 'icao24_fonte' not in df.columns:
        df['icao24_fonte'] = df['icao24'].apply(lambda x: 'radar_diretto' if _clean_icao24_common(x) else 'N/D')
    else:
        df['icao24_fonte'] = df.apply(
            lambda r: r['icao24_fonte'] if str(r.get('icao24_fonte') or '').strip() not in ('', 'N/D', 'nan', 'None')
            else ('radar_diretto' if _clean_icao24_common(r.get('icao24')) else 'N/D'),
            axis=1
        )

    if 'icao24_confidence' not in df.columns:
        df['icao24_confidence'] = df['icao24'].apply(lambda x: 'exact' if _clean_icao24_common(x) else '')
    else:
        df['icao24_confidence'] = df.apply(
            lambda r: r['icao24_confidence'] if str(r.get('icao24_confidence') or '').strip() not in ('', 'nan', 'None')
            else ('exact' if _clean_icao24_common(r.get('icao24')) else ''),
            axis=1
        )

    if 'direzione_sacbo' not in df.columns or 'timestamp' not in df.columns:
        return df

    ts_series = pd.to_datetime(df['timestamp'], format='mixed', errors='coerce')
    existing_dep_icao24 = []
    candidate_arrivals = []
    departures_missing = []

    for idx, row in df.iterrows():
        direz = str(row.get('direzione_sacbo') or '').strip().upper()
        if direz not in ('D', 'A'):
            continue
        ts_val = ts_series.loc[idx]
        icao_val = _clean_icao24_common(row.get('icao24'))
        is_sched = bool(row.get('is_scheduled', False))
        cs = str(row.get('callsign') or '').strip().upper()
        prefix = _extract_airline_prefix_common(cs)
        dest_raw = row.get('destinazione_finale') or row.get('destinazione_origine') or ''
        dest_norm = str(dest_raw).split('/')[0].strip().upper()

        if direz == 'D' and icao_val and pd.notna(ts_val):
            existing_dep_icao24.append((icao_val, ts_val))
        elif direz == 'A' and is_sched and icao_val and pd.notna(ts_val):
            candidate_arrivals.append({
                'idx': idx, 'icao24': icao_val, 'prefix': prefix,
                'dest': dest_norm, 'ts': ts_val
            })
        elif direz == 'D' and is_sched and not icao_val and pd.notna(ts_val):
            departures_missing.append({
                'idx': idx, 'prefix': prefix, 'dest': dest_norm, 'ts': ts_val
            })

    used_arr_indices = set()
    updated = 0
    for dep in departures_missing:
        if not dep['prefix'] or not dep['dest']:
            continue
        valid_matches = []
        for arr in candidate_arrivals:
            if arr['idx'] in used_arr_indices:
                continue
            if arr['prefix'] != dep['prefix'] or arr['dest'] != dep['dest']:
                continue
            delta_min = (dep['ts'] - arr['ts']).total_seconds() / 60.0
            if 20.0 <= delta_min <= 55.0:
                conflict = any(
                    ex_icao == arr['icao24'] and abs((dep['ts'] - ex_ts).total_seconds() / 60.0) <= 120.0
                    for ex_icao, ex_ts in existing_dep_icao24
                )
                if not conflict:
                    valid_matches.append(arr)

        if len(valid_matches) == 1:
            match = valid_matches[0]
            df.at[dep['idx'], 'icao24'] = match['icao24']
            df.at[dep['idx'], 'icao24_fonte'] = 'turnaround_dedotto'
            df.at[dep['idx'], 'icao24_confidence'] = 'high'
            used_arr_indices.add(match['idx'])
            existing_dep_icao24.append((match['icao24'], dep['ts']))
            updated += 1

    if updated > 0:
        logger.info(f"Turnaround ICAO24: recuperati {updated} decolli con vincoli stretti.")
    return df


def fill_unknown_runways_icao24(df):
    """
    DATA-26: Recupera la pista per i decolli N/D usando l'icao24.
    Se lo stesso icao24 ha una pista valida (RWY 10 o RWY 28) in un altro record
    della stessa sessione, la propaga al record mancante.
    """
    if df.empty or 'icao24' not in df.columns or 'pista' not in df.columns:
        return df

    # Mappa degli icao24 che hanno una pista nota
    valid_runways = df[(df['pista'].isin(['RWY 10', 'RWY 28'])) & (df['icao24'].notna())]
    if valid_runways.empty:
        return df

    # Prendiamo la moda (la pista più frequente per quell'icao24)
    icao_runway_map = valid_runways.groupby('icao24')['pista'].agg(
        lambda x: x.mode().iloc[0] if not x.mode().empty else x.iloc[0]
    ).to_dict()

    updated = 0
    for idx, row in df.iterrows():
        if row['pista'] == 'N/D' and row.get('direzione_sacbo') == 'D' and pd.notna(row['icao24']):
            new_rwy = icao_runway_map.get(row['icao24'])
            if new_rwy:
                df.at[idx, 'pista'] = new_rwy
                if 'pista_fonte' in df.columns:
                    df.at[idx, 'pista_fonte'] = 'propagato_icao24'
                updated += 1

    if updated > 0:
        logger.info(f"DATA-26: Recuperati {updated} decolli N/D tramite icao24.")
    return df

def match_extreme_anomalies(df_sched, df_radar, session_date):
    """
    DATA-33: Cerca i voli scheduled senza match nella finestra estesa (+24h).
    """
    import pandas as pd
    
    if df_sched.empty or df_radar.empty:
        return df_sched
        
    unmatched = df_sched[(df_sched['is_scheduled'] == True) & (df_sched['matched_score'] == 0)].copy()
    if unmatched.empty:
        return df_sched

    df_radar['cs_clean'] = df_radar['callsign'].astype(str).str.strip().str.upper()
    df_radar['ts_dt'] = pd.to_datetime(df_radar['timestamp'], errors='coerce')
    
    updated_count = 0
    for idx, row in unmatched.iterrows():
        cs_clean = str(row.get('callsign', '')).strip().upper()
        if not cs_clean:
            continue
            
        sched_time = row.get('timestamp')
        if pd.isna(sched_time) or str(sched_time).strip() == "" or str(sched_time) == "NaT":
            sched_date = row.get('data_riferimento')
            if pd.isna(sched_date) or sched_date is None or str(sched_date).strip() == "":
                sched_date = session_date
            sched_hour = str(row.get('orario_schedulato'))
            if not sched_date or not sched_hour:
                continue
            sched_time = str(sched_date) + " " + sched_hour
            
        try:
            sched_dt = pd.to_datetime(sched_time)
        except:
            continue

        window_start = sched_dt + pd.Timedelta(minutes=180)
        window_end = sched_dt + pd.Timedelta(hours=24)
        
        r_matches = df_radar[
            (df_radar['cs_clean'] == cs_clean) & 
            (df_radar['ts_dt'] >= window_start) & 
            (df_radar['ts_dt'] <= window_end)
        ]
        
        if not r_matches.empty:
            best = r_matches.sort_values('ts_dt').iloc[0]
            
            df_sched.at[idx, 'matched_score'] = 100
            df_sched.at[idx, 'anomalia_estrema'] = True
            df_sched.at[idx, 'pista'] = best['pista']
            df_sched.at[idx, 'timestamp'] = best['timestamp']
            df_sched.at[idx, 'fase_volo'] = best['fase_volo']
            if 'pista_fonte' in df_sched.columns:
                df_sched.at[idx, 'pista_fonte'] = 'radar_diretto'
            
            updated_count += 1

    if updated_count > 0:
        logger.info(f"DATA-33: Recuperati {updated_count} voli con ritardo estremo (>3 ore).")
    
    if 'ts_dt' in df_radar.columns: df_radar.drop(columns=['ts_dt'], inplace=True)
    if 'cs_clean' in df_radar.columns: df_radar.drop(columns=['cs_clean'], inplace=True)
        
    return df_sched


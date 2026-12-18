-- B5 - Integrazione schema (approvato il 15/12/2026)
-- Stato atteso prima: 24 tabelle, 2 viste, 62 indici, 243 colonne, 943 righe
-- Stato atteso dopo:  26 tabelle, 2 viste, 67 indici, 262 colonne, 943 righe
SET client_encoding = 'UTF8';

-- 1. weather_metar (Vol. 2 par. 11.6.8; usata da bgy_tools/metar_fetcher.py)
CREATE TABLE IF NOT EXISTS weather_metar (
    id             BIGSERIAL PRIMARY KEY,
    data_riferimento DATE NOT NULL,
    orario         TIME NOT NULL,
    vento_dir      INTEGER,
    vento_kt       INTEGER,
    visibilita_m   INTEGER,
    temperatura_c  REAL,
    dewpoint_c     REAL,
    pressione_hpa  REAL,
    raw            TEXT,
    imported_at    TIMESTAMP NOT NULL DEFAULT now(),
    CONSTRAINT uniq_weather_metar_data_orario UNIQUE (data_riferimento, orario)
);
CREATE INDEX IF NOT EXISTS idx_metar_data ON weather_metar (data_riferimento);

-- 2. sacbo_pista28_authorizations (Addendum 02, RADAR-18; usata da check_sacbo_pista28.py)
CREATE TABLE IF NOT EXISTS sacbo_pista28_authorizations (
    id              BIGSERIAL PRIMARY KEY,
    callsign        VARCHAR(10) NOT NULL,
    data_riferimento DATE NOT NULL,
    orario          TIME NOT NULL,
    motivo          TEXT,
    imported_at     TIMESTAMP NOT NULL DEFAULT now(),
    CONSTRAINT uniq_sacbo_pista28 UNIQUE (callsign, data_riferimento, orario)
);

-- 3. anomalia_estrema (BOOLEAN nullable, senza DEFAULT; chiusura punto aperto 9d.16)
ALTER TABLE nightly_reports ADD COLUMN IF NOT EXISTS anomalia_estrema BOOLEAN;
ALTER TABLE h24_reports     ADD COLUMN IF NOT EXISTS anomalia_estrema BOOLEAN;
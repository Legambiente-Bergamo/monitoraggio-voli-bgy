-- B5-bis - Integrazione schema (approvato il 15/12/2026)
-- Stato atteso prima: 26 tabelle, 2 viste, 67 indici, 262 colonne, 943 righe
-- Stato atteso dopo:  27 tabelle, 2 viste, 68 indici, 278 colonne, 943 righe
SET client_encoding = 'UTF8';

-- 1. aircraft_hexdb (Addendum 30, DATA-53; cache scritta da bgy_tools/update_aircraft_*)
CREATE TABLE IF NOT EXISTS aircraft_hexdb (
    icao24       VARCHAR(6) PRIMARY KEY,
    registration TEXT,
    typecode     TEXT,
    model        TEXT,
    manufacturer TEXT,
    operator     TEXT,
    built        INTEGER,
    source       TEXT,
    fetched_at   TIMESTAMP NOT NULL DEFAULT now()
);

-- 2. airlines (Addendum 35; lette da bgy_update_rules e bgy_export_web)
ALTER TABLE airlines ADD COLUMN IF NOT EXISTS is_private     BOOLEAN DEFAULT FALSE;
ALTER TABLE airlines ADD COLUMN IF NOT EXISTS is_military    BOOLEAN DEFAULT FALSE;
ALTER TABLE airlines ADD COLUMN IF NOT EXISTS parent_company TEXT;

-- 3. aircraft_models (Addendum 34-36, WEB-14; letta da build_block_fleet)
ALTER TABLE aircraft_models ADD COLUMN IF NOT EXISTS motore         TEXT;
ALTER TABLE aircraft_models ADD COLUMN IF NOT EXISTS max_passeggeri INTEGER;
ALTER TABLE aircraft_models ADD COLUMN IF NOT EXISTS max_carico_kg  INTEGER;

-- 4. aircraft_icao24_db (Eta della Flotta; build_block_fleet, update_aircraft_built/faa)
ALTER TABLE aircraft_icao24_db ADD COLUMN IF NOT EXISTS built INTEGER;
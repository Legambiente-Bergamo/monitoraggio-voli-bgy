-- B7 - BUG-06: indice anti-doppioni su radar_detections
-- Ricrea idx_radar_unique (Addendum 08 del 06/11/2026), assente dal codice di schema.
-- Esecuzione: psql -1 -v ON_ERROR_STOP=1 -f integrazione_schema_b7.sql
CREATE UNIQUE INDEX IF NOT EXISTS idx_radar_unique
    ON public.radar_detections (icao24, "timestamp");
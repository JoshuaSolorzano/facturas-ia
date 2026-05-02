-- Migracion: agregar columnas confianza, es_duplicado y raw_ia_json a facturas
-- Ejecutar UNA SOLA VEZ:
-- psql -U postgres -d invoices_db -f migration_add_confianza_duplicado.sql

ALTER TABLE facturas
    ADD COLUMN IF NOT EXISTS confianza    SMALLINT,        -- 0-100, NULL = no calculado (se trata como 100)
    ADD COLUMN IF NOT EXISTS es_duplicado BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS raw_ia_json  JSONB;           -- respaldo del JSON completo de la IA

-- Renombrar raw_gemini_json a raw_ia_json si aun se usa el nombre viejo
-- (solo si la columna raw_gemini_json existe y raw_ia_json no)
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'facturas' AND column_name = 'raw_gemini_json'
    ) AND NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'facturas' AND column_name = 'raw_ia_json'
    ) THEN
        ALTER TABLE facturas RENAME COLUMN raw_gemini_json TO raw_ia_json;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_facturas_confianza    ON facturas(confianza);
CREATE INDEX IF NOT EXISTS idx_facturas_es_duplicado ON facturas(es_duplicado) WHERE es_duplicado = true;

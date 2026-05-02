-- Migración: soporte para sub-empresas
-- Ejecutar una vez: psql -d facturas_ia -f schema_subempresas.sql

-- 1. Agregar columna empresa_padre_id a empresas
ALTER TABLE empresas
    ADD COLUMN IF NOT EXISTS empresa_padre_id integer REFERENCES empresas(id) ON DELETE CASCADE;

-- 2. Índice para búsquedas rápidas de sub-empresas
CREATE INDEX IF NOT EXISTS idx_empresas_padre ON empresas(empresa_padre_id);

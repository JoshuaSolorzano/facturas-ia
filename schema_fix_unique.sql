-- Correccion del unique constraint en facturas para incluir empresa_id.
-- Ejecutar UNA SOLA VEZ:
-- psql -U postgres -d invoices_db -f schema_fix_unique.sql

-- 1. Eliminar el constraint anterior (solo numero_factura + nit_proveedor)
ALTER TABLE facturas
    DROP CONSTRAINT IF EXISTS facturas_numero_factura_nit_proveedor_key;

-- 2. Crear el nuevo constraint incluyendo empresa_id
--    (permite que dos empresas distintas tengan la misma factura)
ALTER TABLE facturas
    ADD CONSTRAINT facturas_empresa_numero_nit_unique
    UNIQUE (empresa_id, numero_factura, nit_proveedor);

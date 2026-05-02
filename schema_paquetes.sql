-- Migración: sistema de paquetes con expiración a 30 días
-- Ejecutar: psql -U postgres -d invoices_db -f schema_paquetes.sql

CREATE TABLE IF NOT EXISTS paquetes (
    id              SERIAL PRIMARY KEY,
    empresa_id      INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    nombre          VARCHAR(100) NOT NULL,          -- ej: "Estudio x2000"
    facturas_total  INTEGER NOT NULL,               -- facturas compradas
    facturas_usadas INTEGER NOT NULL DEFAULT 0,     -- facturas consumidas
    precio_bs       NUMERIC(10,2) NOT NULL DEFAULT 0,
    fecha_compra    DATE NOT NULL DEFAULT CURRENT_DATE,
    fecha_expira    DATE NOT NULL,                  -- fecha_compra + 30 dias
    activo          BOOLEAN NOT NULL DEFAULT TRUE,
    notas           TEXT,
    creado_en       TIMESTAMP DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_paquetes_empresa ON paquetes(empresa_id);
CREATE INDEX IF NOT EXISTS idx_paquetes_activo  ON paquetes(empresa_id, activo, fecha_expira);

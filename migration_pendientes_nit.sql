-- Migración: facturas pendientes, archivo_path, nit_validado
-- Ejecutar: psql -U postgres -d invoices_db -f migration_pendientes_nit.sql

-- 1. Columnas nuevas en facturas
ALTER TABLE facturas
    ADD COLUMN IF NOT EXISTS archivo_path   TEXT,
    ADD COLUMN IF NOT EXISTS nit_validado   BOOLEAN DEFAULT NULL,
    ADD COLUMN IF NOT EXISTS nit_validado_en TIMESTAMP DEFAULT NULL;

-- 2. Tabla de facturas pendientes de revisión
CREATE TABLE IF NOT EXISTS facturas_pendientes (
    id                  SERIAL PRIMARY KEY,
    empresa_id          INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    usuario_id          INTEGER REFERENCES usuarios(id),
    archivo_path        TEXT    NOT NULL,
    archivo_origen      TEXT    NOT NULL,
    tipo_factura        VARCHAR(10) NOT NULL DEFAULT 'compras',

    -- Datos extraídos por la IA
    nit_proveedor       VARCHAR(20),
    proveedor           TEXT,
    nit_cliente         VARCHAR(20),
    cliente             TEXT,
    numero_factura      VARCHAR(50),
    fecha_factura       DATE,
    codigo_autorizacion TEXT,
    subtotal            NUMERIC(14, 2),
    descuentos          NUMERIC(14, 2) DEFAULT 0,
    base_imponible      NUMERIC(14, 2),
    iva                 NUMERIC(14, 2),
    total               NUMERIC(14, 2),
    confianza           SMALLINT,
    raw_ia_json         JSONB,
    nit_validado        BOOLEAN DEFAULT NULL,

    -- Control de cuota: el paquete ya fue consumido al extraer
    paquete_id          INTEGER REFERENCES paquetes(id),
    es_excedente        BOOLEAN DEFAULT FALSE,

    -- Estado del flujo
    estado              VARCHAR(20) NOT NULL DEFAULT 'pendiente',
    creado_en           TIMESTAMP   NOT NULL DEFAULT NOW(),
    aprobado_en         TIMESTAMP,
    aprobado_por        INTEGER REFERENCES usuarios(id)
);

CREATE INDEX IF NOT EXISTS idx_pendientes_empresa ON facturas_pendientes(empresa_id, estado);
CREATE INDEX IF NOT EXISTS idx_pendientes_creado  ON facturas_pendientes(creado_en DESC);

-- Ejecutar una sola vez:
-- psql -U postgres -d invoices_db -f schema.sql

CREATE TABLE IF NOT EXISTS facturas (
    id                  SERIAL PRIMARY KEY,
    archivo_origen      TEXT        NOT NULL,
    fecha_proceso       TIMESTAMP   NOT NULL DEFAULT NOW(),

    -- Emisor / Proveedor
    nit_proveedor       VARCHAR(20),
    proveedor           TEXT,

    -- Receptor / Cliente
    nit_cliente         VARCHAR(20),
    cliente             TEXT,

    -- Cabecera de factura
    numero_factura      VARCHAR(50),
    fecha_factura       DATE,
    codigo_autorizacion TEXT,

    -- Importes (Bolivia: IVA 13%)
    subtotal            NUMERIC(14, 2),
    descuentos          NUMERIC(14, 2) DEFAULT 0,
    base_imponible      NUMERIC(14, 2),
    iva                 NUMERIC(14, 2),
    total               NUMERIC(14, 2),

    -- Respuesta completa de Gemini para reprocesar sin costo
    raw_gemini_json     JSONB,

    CONSTRAINT uq_numero_factura_nit UNIQUE (numero_factura, nit_proveedor)
);

CREATE TABLE IF NOT EXISTS factura_items (
    id              SERIAL PRIMARY KEY,
    factura_id      INTEGER     NOT NULL REFERENCES facturas(id) ON DELETE CASCADE,
    linea           SMALLINT,
    descripcion     TEXT,
    cantidad        NUMERIC(10, 3),
    precio_unitario NUMERIC(14, 2),
    importe         NUMERIC(14, 2)
);

CREATE INDEX IF NOT EXISTS idx_facturas_fecha ON facturas(fecha_factura);
CREATE INDEX IF NOT EXISTS idx_facturas_nit   ON facturas(nit_proveedor);

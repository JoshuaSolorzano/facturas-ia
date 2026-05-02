-- Migracion multi-tenancy: ejecutar UNA SOLA VEZ despues de schema.sql
-- psql -U postgres -d invoices_db -f schema_multitenancy.sql

-- ============================================================
-- TABLA 1: Planes
-- ============================================================
CREATE TABLE IF NOT EXISTS planes (
    id                  SERIAL PRIMARY KEY,
    nombre              VARCHAR(50)     NOT NULL,
    facturas_incluidas  INTEGER,                        -- NULL = pay as you go (sin limite)
    precio_mensual_bs   NUMERIC(10, 2)  NOT NULL,
    precio_excedente_bs NUMERIC(6, 2)   NOT NULL DEFAULT 2.00,
    activo              BOOLEAN         NOT NULL DEFAULT true,
    creado_en           TIMESTAMP       NOT NULL DEFAULT NOW()
);

INSERT INTO planes (nombre, facturas_incluidas, precio_mensual_bs) VALUES
    ('basico',        100,  150.00),
    ('profesional',   500,  500.00),
    ('estudio',      2000, 1500.00),
    ('paygo',        NULL,    0.00)
ON CONFLICT DO NOTHING;

-- ============================================================
-- TABLA 2: Empresas (cada cliente del sistema)
-- ============================================================
CREATE TABLE IF NOT EXISTS empresas (
    id              SERIAL PRIMARY KEY,
    nombre          VARCHAR(200)    NOT NULL,
    nit             VARCHAR(20),
    email_contacto  VARCHAR(200)    NOT NULL UNIQUE,
    telefono        VARCHAR(30),
    plan_id         INTEGER         NOT NULL REFERENCES planes(id),
    activa          BOOLEAN         NOT NULL DEFAULT true,
    fecha_inicio    DATE            NOT NULL DEFAULT CURRENT_DATE,
    notas           TEXT,
    creado_en       TIMESTAMP       NOT NULL DEFAULT NOW(),
    actualizado_en  TIMESTAMP       NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_empresas_nit ON empresas(nit);

-- ============================================================
-- TABLA 3: Usuarios de cada empresa
-- ============================================================
CREATE TABLE IF NOT EXISTS usuarios (
    id              SERIAL PRIMARY KEY,
    empresa_id      INTEGER         NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    nombre          VARCHAR(200)    NOT NULL,
    email           VARCHAR(200)    NOT NULL UNIQUE,
    password_hash   VARCHAR(200)    NOT NULL,
    rol             VARCHAR(20)     NOT NULL DEFAULT 'usuario',  -- 'admin_empresa' | 'usuario'
    activo          BOOLEAN         NOT NULL DEFAULT true,
    ultimo_acceso   TIMESTAMP,
    creado_en       TIMESTAMP       NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_usuarios_empresa ON usuarios(empresa_id);
CREATE INDEX IF NOT EXISTS idx_usuarios_email   ON usuarios(email);

-- ============================================================
-- TABLA 4: Uso mensual por empresa (historial de facturacion)
-- ============================================================
CREATE TABLE IF NOT EXISTS uso_mensual (
    id                  SERIAL PRIMARY KEY,
    empresa_id          INTEGER         NOT NULL REFERENCES empresas(id),
    anio                SMALLINT        NOT NULL,
    mes                 SMALLINT        NOT NULL,   -- 1-12
    facturas_plan       INTEGER         NOT NULL DEFAULT 0,
    facturas_excedente  INTEGER         NOT NULL DEFAULT 0,
    cerrado             BOOLEAN         NOT NULL DEFAULT false,
    creado_en           TIMESTAMP       NOT NULL DEFAULT NOW(),
    actualizado_en      TIMESTAMP       NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_empresa_mes UNIQUE (empresa_id, anio, mes)
);

CREATE INDEX IF NOT EXISTS idx_uso_mensual_empresa ON uso_mensual(empresa_id);
CREATE INDEX IF NOT EXISTS idx_uso_mensual_periodo ON uso_mensual(anio, mes);

-- ============================================================
-- TABLA 5: Super admins (separado de usuarios de empresas)
-- ============================================================
CREATE TABLE IF NOT EXISTS super_admins (
    id              SERIAL PRIMARY KEY,
    nombre          VARCHAR(200)    NOT NULL,
    email           VARCHAR(200)    NOT NULL UNIQUE,
    password_hash   VARCHAR(200)    NOT NULL,
    activo          BOOLEAN         NOT NULL DEFAULT true,
    creado_en       TIMESTAMP       NOT NULL DEFAULT NOW()
);

-- ============================================================
-- MODIFICAR tabla facturas existente
-- ============================================================
ALTER TABLE facturas
    ADD COLUMN IF NOT EXISTS empresa_id     INTEGER REFERENCES empresas(id),
    ADD COLUMN IF NOT EXISTS usuario_id     INTEGER REFERENCES usuarios(id),
    ADD COLUMN IF NOT EXISTS tipo_factura   VARCHAR(10) DEFAULT 'compras',  -- 'compras' | 'ventas'
    ADD COLUMN IF NOT EXISTS es_excedente   BOOLEAN NOT NULL DEFAULT false;

CREATE INDEX IF NOT EXISTS idx_facturas_empresa      ON facturas(empresa_id);
CREATE INDEX IF NOT EXISTS idx_facturas_empresa_fecha ON facturas(empresa_id, fecha_proceso);

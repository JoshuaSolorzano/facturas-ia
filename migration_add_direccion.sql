-- Agrega columna direccion a la tabla empresas
ALTER TABLE empresas ADD COLUMN IF NOT EXISTS direccion VARCHAR(300);

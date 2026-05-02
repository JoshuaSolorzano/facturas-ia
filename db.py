import os
import json
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

load_dotenv()

def _get_engine():
    host     = os.getenv("DB_HOST", "localhost")
    port     = os.getenv("DB_PORT", "5432")
    name     = os.getenv("DB_NAME", "invoices_db")
    user     = os.getenv("DB_USER", "postgres")
    password = os.getenv("DB_PASSWORD", "")
    url = f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{name}"
    return create_engine(url)

engine = _get_engine()


def _es_duplicado(conn, numero_factura, nit_proveedor, empresa_id) -> bool:
    """Retorna True si ya existe una factura con mismo numero+nit+empresa."""
    if not numero_factura or not nit_proveedor:
        return False
    row = conn.execute(text("""
        SELECT id FROM facturas
        WHERE numero_factura = :nf
          AND nit_proveedor  = :nit
          AND empresa_id     = :eid
        LIMIT 1
    """), {"nf": str(numero_factura), "nit": str(nit_proveedor), "eid": empresa_id}).fetchone()
    return row is not None


def insert_factura(data: dict, empresa_id: int, usuario_id: int = None,
                   tipo_factura: str = "compras", es_excedente: bool = False,
                   archivo_path: str = None) -> int:
    """Inserta o actualiza una factura. Devuelve el ID."""
    raw_json = json.dumps(data.get("raw_ia_json", {}))

    sql = text("""
        INSERT INTO facturas (
            archivo_origen, archivo_path, nit_proveedor, proveedor,
            nit_cliente, cliente,
            numero_factura, fecha_factura, codigo_autorizacion,
            subtotal, descuentos, base_imponible, iva, total,
            raw_ia_json, empresa_id, usuario_id, tipo_factura, es_excedente, es_duplicado,
            confianza
        ) VALUES (
            :archivo_origen, :archivo_path, :nit_proveedor, :proveedor,
            :nit_cliente, :cliente,
            :numero_factura, :fecha_factura, :codigo_autorizacion,
            :subtotal, :descuentos, :base_imponible, :iva, :total,
            :raw_ia_json, :empresa_id, :usuario_id, :tipo_factura, :es_excedente, :es_duplicado,
            :confianza
        )
        ON CONFLICT (numero_factura, nit_proveedor, empresa_id)
        DO UPDATE SET
            archivo_origen      = EXCLUDED.archivo_origen,
            archivo_path        = COALESCE(EXCLUDED.archivo_path, facturas.archivo_path),
            proveedor           = EXCLUDED.proveedor,
            nit_cliente         = EXCLUDED.nit_cliente,
            cliente             = EXCLUDED.cliente,
            fecha_factura       = EXCLUDED.fecha_factura,
            codigo_autorizacion = EXCLUDED.codigo_autorizacion,
            subtotal            = EXCLUDED.subtotal,
            descuentos          = EXCLUDED.descuentos,
            base_imponible      = EXCLUDED.base_imponible,
            iva                 = EXCLUDED.iva,
            total               = EXCLUDED.total,
            raw_ia_json         = EXCLUDED.raw_ia_json,
            tipo_factura        = EXCLUDED.tipo_factura,
            es_excedente        = EXCLUDED.es_excedente,
            es_duplicado        = EXCLUDED.es_duplicado,
            confianza           = EXCLUDED.confianza,
            fecha_proceso       = NOW()
        RETURNING id
    """)

    with engine.connect() as conn:
        duplicado = _es_duplicado(conn, data.get("numero_factura"),
                                  data.get("nit_proveedor"), empresa_id)
        result = conn.execute(sql, {
            "archivo_origen":      data.get("archivo_origen"),
            "archivo_path":        archivo_path,
            "nit_proveedor":       data.get("nit_proveedor"),
            "proveedor":           data.get("proveedor"),
            "nit_cliente":         data.get("nit_cliente"),
            "cliente":             data.get("cliente"),
            "numero_factura":      str(data["numero_factura"]) if data.get("numero_factura") is not None else None,
            "fecha_factura":       data.get("fecha_factura"),
            "codigo_autorizacion": data.get("codigo_autorizacion"),
            "subtotal":            data.get("subtotal"),
            "descuentos":          data.get("descuentos", 0),
            "base_imponible":      data.get("base_imponible"),
            "iva":                 data.get("iva"),
            "total":               data.get("total"),
            "raw_ia_json":         raw_json,
            "empresa_id":          empresa_id,
            "usuario_id":          usuario_id,
            "tipo_factura":        tipo_factura,
            "es_excedente":        es_excedente,
            "es_duplicado":        duplicado,
            "confianza":           data.get("confianza", 100),
        })
        factura_id = result.fetchone()[0]
        conn.commit()

    return factura_id


def update_factura(factura_id: int, data: dict) -> bool:
    """Actualiza los datos extraídos de una factura existente (reprocesamiento). Devuelve True si actualizó."""
    raw_json = json.dumps(data.get("raw_ia_json", {}))
    with engine.connect() as conn:
        result = conn.execute(text("""
            UPDATE facturas SET
                nit_proveedor       = :nit_proveedor,
                proveedor           = :proveedor,
                nit_cliente         = :nit_cliente,
                cliente             = :cliente,
                numero_factura      = :numero_factura,
                fecha_factura       = :fecha_factura,
                codigo_autorizacion = :codigo_autorizacion,
                subtotal            = :subtotal,
                descuentos          = :descuentos,
                base_imponible      = :base_imponible,
                iva                 = :iva,
                total               = :total,
                raw_ia_json         = :raw_ia_json,
                confianza           = :confianza,
                nit_validado        = NULL,
                fecha_proceso       = NOW()
            WHERE id = :fid
        """), {
            "fid":                 factura_id,
            "nit_proveedor":       data.get("nit_proveedor"),
            "proveedor":           data.get("proveedor"),
            "nit_cliente":         data.get("nit_cliente"),
            "cliente":             data.get("cliente"),
            "numero_factura":      str(data["numero_factura"]) if data.get("numero_factura") is not None else None,
            "fecha_factura":       data.get("fecha_factura"),
            "codigo_autorizacion": data.get("codigo_autorizacion"),
            "subtotal":            data.get("subtotal"),
            "descuentos":          data.get("descuentos", 0),
            "base_imponible":      data.get("base_imponible"),
            "iva":                 data.get("iva"),
            "total":               data.get("total"),
            "raw_ia_json":         raw_json,
            "confianza":           data.get("confianza", 100),
        })
        conn.commit()
        return result.rowcount > 0


def insert_factura_pendiente(data: dict, empresa_id: int, usuario_id: int,
                              tipo_factura: str, archivo_path: str,
                              paquete_id: int, es_excedente: bool = False) -> int:
    """Guarda una factura en la cola de pendientes. Devuelve el ID."""
    raw_json = json.dumps(data.get("raw_ia_json", {}))
    with engine.connect() as conn:
        result = conn.execute(text("""
            INSERT INTO facturas_pendientes (
                empresa_id, usuario_id, archivo_path, archivo_origen, tipo_factura,
                nit_proveedor, proveedor, nit_cliente, cliente,
                numero_factura, fecha_factura, codigo_autorizacion,
                subtotal, descuentos, base_imponible, iva, total,
                confianza, raw_ia_json, paquete_id, es_excedente
            ) VALUES (
                :empresa_id, :usuario_id, :archivo_path, :archivo_origen, :tipo_factura,
                :nit_proveedor, :proveedor, :nit_cliente, :cliente,
                :numero_factura, :fecha_factura, :codigo_autorizacion,
                :subtotal, :descuentos, :base_imponible, :iva, :total,
                :confianza, :raw_ia_json, :paquete_id, :es_excedente
            )
            RETURNING id
        """), {
            "empresa_id":          empresa_id,
            "usuario_id":          usuario_id,
            "archivo_path":        archivo_path,
            "archivo_origen":      data.get("archivo_origen"),
            "tipo_factura":        tipo_factura,
            "nit_proveedor":       data.get("nit_proveedor"),
            "proveedor":           data.get("proveedor"),
            "nit_cliente":         data.get("nit_cliente"),
            "cliente":             data.get("cliente"),
            "numero_factura":      str(data["numero_factura"]) if data.get("numero_factura") is not None else None,
            "fecha_factura":       data.get("fecha_factura"),
            "codigo_autorizacion": data.get("codigo_autorizacion"),
            "subtotal":            data.get("subtotal"),
            "descuentos":          data.get("descuentos", 0),
            "base_imponible":      data.get("base_imponible"),
            "iva":                 data.get("iva"),
            "total":               data.get("total"),
            "confianza":           data.get("confianza", 100),
            "raw_ia_json":         raw_json,
            "paquete_id":          paquete_id,
            "es_excedente":        es_excedente,
        })
        pendiente_id = result.fetchone()[0]
        conn.commit()
    return pendiente_id


def aprobar_pendiente(pendiente_id: int, usuario_id: int) -> int | None:
    """
    Aprueba una factura pendiente: la mueve a la tabla facturas y marca como aprobada.
    El saldo ya fue consumido al extraer. Devuelve el factura_id o None si no existe.
    """
    with engine.connect() as conn:
        p = conn.execute(text("""
            SELECT * FROM facturas_pendientes
            WHERE id = :pid AND estado = 'pendiente'
        """), {"pid": pendiente_id}).fetchone()

        if not p:
            return None

        # Mover archivo de pendientes a originales
        from pathlib import Path
        src = Path(p.archivo_path)
        if src.exists():
            dest_dir = Path("uploads/originales") / str(p.empresa_id)
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / src.name
            src.rename(dest)
            archivo_path_final = str(dest)
        else:
            archivo_path_final = p.archivo_path

        # Insertar en facturas (con upsert)
        raw_json = p.raw_ia_json if isinstance(p.raw_ia_json, str) else json.dumps(p.raw_ia_json or {})
        duplicado = _es_duplicado(conn, p.numero_factura, p.nit_proveedor, p.empresa_id)

        result = conn.execute(text("""
            INSERT INTO facturas (
                archivo_origen, archivo_path, nit_proveedor, proveedor,
                nit_cliente, cliente, numero_factura, fecha_factura, codigo_autorizacion,
                subtotal, descuentos, base_imponible, iva, total,
                raw_ia_json, empresa_id, usuario_id, tipo_factura,
                es_excedente, es_duplicado, confianza
            ) VALUES (
                :archivo_origen, :archivo_path, :nit_proveedor, :proveedor,
                :nit_cliente, :cliente, :numero_factura, :fecha_factura, :codigo_autorizacion,
                :subtotal, :descuentos, :base_imponible, :iva, :total,
                :raw_ia_json, :empresa_id, :usuario_id, :tipo_factura,
                :es_excedente, :es_duplicado, :confianza
            )
            ON CONFLICT (numero_factura, nit_proveedor, empresa_id)
            DO UPDATE SET
                archivo_path        = COALESCE(EXCLUDED.archivo_path, facturas.archivo_path),
                proveedor           = EXCLUDED.proveedor,
                nit_cliente         = EXCLUDED.nit_cliente,
                cliente             = EXCLUDED.cliente,
                fecha_factura       = EXCLUDED.fecha_factura,
                codigo_autorizacion = EXCLUDED.codigo_autorizacion,
                subtotal            = EXCLUDED.subtotal,
                descuentos          = EXCLUDED.descuentos,
                base_imponible      = EXCLUDED.base_imponible,
                iva                 = EXCLUDED.iva,
                total               = EXCLUDED.total,
                raw_ia_json         = EXCLUDED.raw_ia_json,
                confianza           = EXCLUDED.confianza,
                fecha_proceso       = NOW()
            RETURNING id
        """), {
            "archivo_origen":      p.archivo_origen,
            "archivo_path":        archivo_path_final,
            "nit_proveedor":       p.nit_proveedor,
            "proveedor":           p.proveedor,
            "nit_cliente":         p.nit_cliente,
            "cliente":             p.cliente,
            "numero_factura":      p.numero_factura,
            "fecha_factura":       p.fecha_factura,
            "codigo_autorizacion": p.codigo_autorizacion,
            "subtotal":            p.subtotal,
            "descuentos":          p.descuentos or 0,
            "base_imponible":      p.base_imponible,
            "iva":                 p.iva,
            "total":               p.total,
            "raw_ia_json":         raw_json,
            "empresa_id":          p.empresa_id,
            "usuario_id":          p.usuario_id,
            "tipo_factura":        p.tipo_factura,
            "es_excedente":        p.es_excedente,
            "es_duplicado":        duplicado,
            "confianza":           p.confianza,
        })
        factura_id = result.fetchone()[0]

        # Marcar pendiente como aprobado
        conn.execute(text("""
            UPDATE facturas_pendientes
            SET estado = 'aprobado', aprobado_en = NOW(), aprobado_por = :uid
            WHERE id = :pid
        """), {"uid": usuario_id, "pid": pendiente_id})

        conn.commit()

    return factura_id


def rechazar_pendiente(pendiente_id: int, empresa_id: int) -> dict | None:
    """
    Rechaza una factura pendiente: revierte el consumo de cuota y borra el archivo.
    Devuelve dict con paquete_id para que el caller pueda revertir la cuota.
    """
    with engine.connect() as conn:
        p = conn.execute(text("""
            SELECT id, archivo_path, paquete_id FROM facturas_pendientes
            WHERE id = :pid AND empresa_id = :eid AND estado = 'pendiente'
        """), {"pid": pendiente_id, "eid": empresa_id}).fetchone()

        if not p:
            return None

        # Borrar archivo
        from pathlib import Path
        src = Path(p.archivo_path)
        src.unlink(missing_ok=True)

        conn.execute(text("""
            UPDATE facturas_pendientes SET estado = 'rechazado' WHERE id = :pid
        """), {"pid": p.id})
        conn.commit()

    return {"paquete_id": p.paquete_id}


def insert_items(factura_id: int, items: list):
    """Elimina items anteriores e inserta los nuevos."""
    if not items:
        return

    with engine.connect() as conn:
        conn.execute(text("DELETE FROM factura_items WHERE factura_id = :fid"), {"fid": factura_id})

        for i, item in enumerate(items, start=1):
            conn.execute(text("""
                INSERT INTO factura_items (factura_id, linea, descripcion, cantidad, precio_unitario, importe)
                VALUES (:factura_id, :linea, :descripcion, :cantidad, :precio_unitario, :importe)
            """), {
                "factura_id":      factura_id,
                "linea":           item.get("linea", i),
                "descripcion":     item.get("descripcion"),
                "cantidad":        item.get("cantidad"),
                "precio_unitario": item.get("precio_unitario"),
                "importe":         item.get("importe"),
            })

        conn.commit()

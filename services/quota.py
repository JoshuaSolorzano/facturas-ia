"""
Servicio de cuota: verifica y consume paquetes de facturas de una empresa.
CRITICO: Todo procesamiento debe pasar por aqui ANTES de llamar a Groq.

Logica:
- La empresa tiene N paquetes activos (no expirados, con facturas disponibles).
- Se consume siempre del paquete mas antiguo primero (FIFO).
- Si no hay paquetes activos -> SinCuotaError.
- No hay excedentes: si no hay saldo, se bloquea el procesamiento.
"""
from datetime import date
from sqlalchemy import text
from models.base import SessionLocal


class EmpresaInactivaError(Exception):
    pass


class EmpresaNoEncontradaError(Exception):
    pass


class SinCuotaError(Exception):
    """La empresa no tiene paquetes activos con saldo disponible."""
    pass


def _empresa_facturacion_id(db, empresa_id: int) -> int:
    """
    Retorna el ID de la empresa donde se encuentran los paquetes.
    Si la empresa tiene empresa_padre_id, los paquetes están en el padre.
    """
    row = db.execute(text("""
        SELECT empresa_padre_id FROM empresas WHERE id = :eid
    """), {"eid": empresa_id}).fetchone()
    if row and row.empresa_padre_id:
        return row.empresa_padre_id
    return empresa_id


def verificar_y_consumir(empresa_id: int) -> dict:
    """
    Verifica si la empresa tiene cuota disponible y consume 1 factura
    del paquete activo mas antiguo (FIFO).
    Si es sub-empresa, consume del paquete de la empresa padre.

    Retorna:
        {"paquete_id": int, "paquete_nombre": str,
         "facturas_restantes": int, "dias_restantes": int}
    Lanza:
        EmpresaInactivaError, EmpresaNoEncontradaError, SinCuotaError
    """
    hoy = date.today()

    with SessionLocal() as db:
        # 1. Verificar empresa activa
        empresa = db.execute(text("""
            SELECT id, activa FROM empresas WHERE id = :eid
        """), {"eid": empresa_id}).fetchone()

        if not empresa:
            raise EmpresaNoEncontradaError(f"Empresa {empresa_id} no encontrada")
        if not empresa.activa:
            raise EmpresaInactivaError(f"Empresa {empresa_id} esta desactivada")

        # Si es sub-empresa, los paquetes están en el padre
        facturacion_id = _empresa_facturacion_id(db, empresa_id)

        # 2. Buscar paquete activo mas antiguo con saldo (FIFO)
        paquete = db.execute(text("""
            SELECT id, nombre, facturas_total, facturas_usadas, fecha_expira
            FROM paquetes
            WHERE empresa_id = :eid
              AND activo = TRUE
              AND fecha_expira >= :hoy
              AND facturas_usadas < facturas_total
            ORDER BY fecha_compra ASC, id ASC
            LIMIT 1
        """), {"eid": facturacion_id, "hoy": hoy}).fetchone()

        if not paquete:
            raise SinCuotaError(
                "No hay paquetes activos con saldo disponible. "
                "Contacta al administrador para recargar."
            )

        # 3. Consumir 1 factura del paquete (UPDATE atomico)
        db.execute(text("""
            UPDATE paquetes
            SET facturas_usadas = facturas_usadas + 1
            WHERE id = :pid
        """), {"pid": paquete.id})
        db.commit()

        restantes = paquete.facturas_total - paquete.facturas_usadas - 1
        dias = (paquete.fecha_expira - hoy).days

        return {
            "paquete_id":          paquete.id,
            "paquete_nombre":      paquete.nombre,
            "facturas_restantes":  restantes,
            "dias_restantes":      dias,
            # Compatibilidad con codigo existente que usa es_excedente
            "es_excedente":        False,
            "costo_bs":            0.0,
        }


def revertir_consumo(empresa_id: int, paquete_id: int = None):
    """
    Revierte el consumo de 1 factura si el procesamiento falla despues de verificar_y_consumir.
    """
    if paquete_id is None:
        return
    with SessionLocal() as db:
        db.execute(text("""
            UPDATE paquetes
            SET facturas_usadas = GREATEST(facturas_usadas - 1, 0)
            WHERE id = :pid
        """), {"pid": paquete_id})
        db.commit()


def agregar_paquete(empresa_id: int, nombre: str, facturas: int,
                    precio_bs: float = 0.0, notas: str = None) -> int:
    """
    Agrega un paquete de facturas a una empresa.
    Expira 30 dias desde hoy.
    Retorna el ID del paquete creado.
    """
    from datetime import timedelta
    hoy = date.today()
    expira = hoy + timedelta(days=30)

    with SessionLocal() as db:
        result = db.execute(text("""
            INSERT INTO paquetes
                (empresa_id, nombre, facturas_total, precio_bs, fecha_compra, fecha_expira, notas)
            VALUES
                (:eid, :nombre, :facturas, :precio, :hoy, :expira, :notas)
            RETURNING id
        """), {
            "eid":      empresa_id,
            "nombre":   nombre,
            "facturas": facturas,
            "precio":   precio_bs,
            "hoy":      hoy,
            "expira":   expira,
            "notas":    notas,
        })
        paquete_id = result.fetchone()[0]
        db.commit()
    return paquete_id


def listar_paquetes(empresa_id: int) -> list:
    """
    Retorna los paquetes activos y expirados de una empresa.
    """
    hoy = date.today()
    with SessionLocal() as db:
        rows = db.execute(text("""
            SELECT id, nombre, facturas_total, facturas_usadas,
                   precio_bs, fecha_compra, fecha_expira, activo,
                   (fecha_expira >= :hoy AND activo AND facturas_usadas < facturas_total) AS vigente
            FROM paquetes
            WHERE empresa_id = :eid
            ORDER BY fecha_compra DESC, id DESC
        """), {"eid": empresa_id, "hoy": hoy}).fetchall()
    return rows


def resumen_cuota(empresa_id: int) -> dict:
    """
    Resumen de saldo disponible para mostrar en el dashboard.
    Si es sub-empresa, muestra el saldo del padre.
    """
    hoy = date.today()
    with SessionLocal() as db:
        facturacion_id = _empresa_facturacion_id(db, empresa_id)
        rows = db.execute(text("""
            SELECT
                SUM(facturas_total - facturas_usadas) AS facturas_disponibles,
                SUM(facturas_total)                   AS facturas_total,
                SUM(facturas_usadas)                  AS facturas_usadas,
                MIN(fecha_expira)                     AS proxima_expiracion
            FROM paquetes
            WHERE empresa_id = :eid
              AND activo = TRUE
              AND fecha_expira >= :hoy
              AND facturas_usadas < facturas_total
        """), {"eid": facturacion_id, "hoy": hoy}).fetchone()

    disponibles = int(rows.facturas_disponibles or 0)
    total       = int(rows.facturas_total or 0)
    usadas      = int(rows.facturas_usadas or 0)
    prox_exp    = rows.proxima_expiracion

    dias_exp = None
    if prox_exp:
        dias_exp = (prox_exp - hoy).days

    return {
        "facturas_disponibles":  disponibles,
        "facturas_total":        total,
        "facturas_usadas":       usadas,
        "proxima_expiracion":    prox_exp,
        "dias_hasta_expiracion": dias_exp,
        "tiene_saldo":           disponibles > 0,
    }

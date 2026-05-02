"""
Validación de NIT contra el padrón del SIN Bolivia.
Consulta la página de impuestos.gob.bo y parsea el resultado.
No es bloqueante: se ejecuta en un thread separado después de guardar la factura.
"""
import re
import time
import logging
import threading
from sqlalchemy import text
from models.base import SessionLocal

# Cache en memoria para no consultar el mismo NIT dos veces en la misma sesión
_cache: dict[str, bool | None] = {}
_cache_lock = threading.Lock()

CONSULTA_URL = "https://serviciosnet.impuestos.gob.bo/consultarestadotributario/consultaContribuyente"


def _consultar_sin(nit: str) -> bool | None:
    """
    Consulta el SIN Bolivia para verificar si el NIT existe y está activo.
    Retorna:
        True  — NIT válido y activo
        False — NIT no encontrado o inactivo
        None  — No se pudo consultar (timeout, error de red, etc.)
    """
    try:
        import httpx
        with httpx.Client(timeout=10, follow_redirects=True) as client:
            resp = client.get(
                CONSULTA_URL,
                params={"nit": nit},
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                    "Accept": "text/html,application/xhtml+xml",
                }
            )
            if resp.status_code != 200:
                return None

            html = resp.text.lower()

            # El SIN devuelve páginas con indicadores de estado
            if "no encontrado" in html or "no existe" in html or "nit no registrado" in html:
                return False
            if "activo" in html or "habilitado" in html or "estado tributario" in html:
                return True

            return None
    except Exception as e:
        logging.warning(f"SIN validator: error consultando NIT {nit}: {e}")
        return None


def validar_nit_async(factura_id: int, nit: str, empresa_id: int):
    """
    Lanza la validación del NIT en un thread separado y actualiza la BD al terminar.
    Llama a esta función DESPUÉS de hacer insert_factura().
    """
    if not nit or not nit.strip():
        return

    def _worker():
        time.sleep(0.5)  # pequeño delay para no saturar el SIN
        nit_limpio = nit.strip()

        # Revisar cache
        with _cache_lock:
            if nit_limpio in _cache:
                resultado = _cache[nit_limpio]
            else:
                resultado = _consultar_sin(nit_limpio)
                _cache[nit_limpio] = resultado

        if resultado is None:
            return  # No actualizar si no se pudo consultar

        try:
            with SessionLocal() as db:
                db.execute(text("""
                    UPDATE facturas
                    SET nit_validado = :val, nit_validado_en = NOW()
                    WHERE id = :fid AND empresa_id = :eid
                """), {"val": resultado, "fid": factura_id, "eid": empresa_id})
                db.commit()
        except Exception as e:
            logging.warning(f"SIN validator: error actualizando factura {factura_id}: {e}")

    t = threading.Thread(target=_worker, daemon=True)
    t.start()


def validar_nit_pendiente_async(pendiente_id: int, nit: str):
    """
    Versión para facturas_pendientes: actualiza la tabla pendientes en vez de facturas.
    """
    if not nit or not nit.strip():
        return

    def _worker():
        time.sleep(0.5)
        nit_limpio = nit.strip()

        with _cache_lock:
            if nit_limpio in _cache:
                resultado = _cache[nit_limpio]
            else:
                resultado = _consultar_sin(nit_limpio)
                _cache[nit_limpio] = resultado

        if resultado is None:
            return

        try:
            with SessionLocal() as db:
                db.execute(text("""
                    UPDATE facturas_pendientes
                    SET nit_validado = :val
                    WHERE id = :pid
                """), {"val": resultado, "pid": pendiente_id})
                db.commit()
        except Exception:
            pass

    t = threading.Thread(target=_worker, daemon=True)
    t.start()

"""
Tareas Celery para procesamiento de facturas en background.
Cada tarea procesa UN archivo y actualiza el progreso del job en Redis.
"""
import os
import json
import logging
import tempfile
from pathlib import Path

import redis
from dotenv import load_dotenv

from services.celery_app import celery_app
from services import quota
from processor import get_images, es_xml
from extractor import extract
from extractor_xml import extract_xml
from db import insert_factura, insert_items

load_dotenv()

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
_redis = redis.from_url(REDIS_URL, decode_responses=True)

logger = logging.getLogger(__name__)


def _job_key(job_id: str) -> str:
    return f"job:{job_id}"


def crear_job(job_id: str, total: int, empresa_id: int, usuario_id: int, tipo: str):
    """Inicializa el estado del job en Redis."""
    _redis.hmset(_job_key(job_id), {
        "total":      total,
        "procesadas": 0,
        "errores":    0,
        "estado":     "procesando",
        "empresa_id": empresa_id,
        "usuario_id": usuario_id,
        "tipo":       tipo,
        "resultados": json.dumps([]),
    })
    # Expira en 24 horas
    _redis.expire(_job_key(job_id), 86400)


def obtener_job(job_id: str) -> dict | None:
    """Lee el estado actual del job desde Redis."""
    data = _redis.hgetall(_job_key(job_id))
    if not data:
        return None
    data["resultados"] = json.loads(data.get("resultados", "[]"))
    data["total"]      = int(data.get("total", 0))
    data["procesadas"] = int(data.get("procesadas", 0))
    data["errores"]    = int(data.get("errores", 0))
    return data


def _agregar_resultado(job_id: str, resultado: dict, exito: bool):
    """Agrega un resultado al job y actualiza contadores de forma atomica.
    Usa WATCH + MULTI/EXEC para evitar race conditions con workers concurrentes.
    """
    key = _job_key(job_id)
    max_intentos = 10
    for _ in range(max_intentos):
        try:
            with _redis.pipeline() as pipe:
                pipe.watch(key)
                raw = pipe.hget(key, "resultados") or "[]"
                resultados = json.loads(raw)
                resultados.append(resultado)

                pipe.multi()
                pipe.hset(key, "resultados", json.dumps(resultados))
                pipe.hincrby(key, "procesadas", 1)
                if not exito:
                    pipe.hincrby(key, "errores", 1)
                pipe.execute()
                break  # exito, salir del loop
        except Exception:
            # WatchError u otro error transitorio — reintentar
            continue

    # Verificar si el job termino (lectura simple, no critica si hay desfase de 1)
    data = _redis.hgetall(key)
    if int(data.get("procesadas", 0)) >= int(data.get("total", 0)):
        _redis.hset(key, "estado", "completado")


@celery_app.task(bind=True, max_retries=2, default_retry_delay=5)
def procesar_archivo(self, job_id: str, nombre: str, contenido_b64: str,
                     empresa_id: int, usuario_id: int, tipo: str):
    """
    Tarea Celery: procesa un archivo (imagen/PDF/XML) y guarda en BD.
    contenido_b64: contenido del archivo en base64.
    """
    import base64

    tmp_path = None
    paquete_id = None

    try:
        # Verificar y consumir cuota
        try:
            cuota_info = quota.verificar_y_consumir(empresa_id)
            paquete_id = cuota_info["paquete_id"]
        except quota.SinCuotaError as e:
            _agregar_resultado(job_id, {
                "nombre": nombre, "ok": False, "error": str(e)
            }, exito=False)
            return
        except quota.EmpresaInactivaError as e:
            _agregar_resultado(job_id, {
                "nombre": nombre, "ok": False, "error": str(e)
            }, exito=False)
            return

        # Guardar archivo temporal
        ext = Path(nombre).suffix.lower()
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as f:
            f.write(base64.b64decode(contenido_b64))
            tmp_path = f.name

        # Procesar
        if es_xml(tmp_path):
            data = extract_xml(tmp_path)
        else:
            images = get_images(tmp_path)
            data = extract(images)

        data["archivo_origen"] = nombre

        factura_id = insert_factura(
            data,
            empresa_id=empresa_id,
            usuario_id=usuario_id,
            tipo_factura=tipo,
            es_excedente=cuota_info["es_excedente"],
        )
        insert_items(factura_id, data.get("items") or [])

        _agregar_resultado(job_id, {
            "nombre":         nombre,
            "ok":             True,
            "factura_id":     factura_id,
            "numero_factura": data.get("numero_factura"),
            "fecha_factura":  str(data.get("fecha_factura") or ""),
            "proveedor":      data.get("proveedor"),
            "cliente":        data.get("cliente"),
            "nit_proveedor":  data.get("nit_proveedor"),
            "nit_cliente":    data.get("nit_cliente"),
            "subtotal":       data.get("subtotal"),
            "iva":            data.get("iva"),
            "total":          data.get("total"),
            "tipo":           tipo,
            "confianza":      data.get("confianza", 100),
        }, exito=True)

    except Exception as exc:
        if paquete_id:
            quota.revertir_consumo(empresa_id, paquete_id=paquete_id)
        logger.exception(f"Error procesando {nombre} en job {job_id}")
        try:
            raise self.retry(exc=exc)
        except self.MaxRetriesExceededError:
            _agregar_resultado(job_id, {
                "nombre": nombre, "ok": False, "error": str(exc)
            }, exito=False)
    finally:
        if tmp_path:
            Path(tmp_path).unlink(missing_ok=True)

"""
Borrado automatico de imagenes de facturas con mas de 24 horas.
Se ejecuta diariamente a las 3:00 AM via Programador de tareas de Windows.

Extensiones que borra: .jpg .jpeg .png .pdf
Carpetas monitoreadas: raiz del proyecto y cualquier subcarpeta llamada
                       "facturas", "uploads" o "temp"

Instalacion en Programador de Tareas de Windows:
    Programa : C:\ruta\al\proyecto\.venv\Scripts\python.exe
    Argumentos: C:\ruta\al\proyecto\tasks\limpiar_imagenes.py
    Desencadenador: Diario a las 03:00
"""
import os
import sys
import time
import logging
from datetime import datetime, timedelta
from pathlib import Path

# Raiz del proyecto = carpeta padre de tasks/
RAIZ = Path(__file__).resolve().parent.parent

LOG_PATH = RAIZ / "logs" / "limpieza.log"
os.makedirs(LOG_PATH.parent, exist_ok=True)

logging.basicConfig(
    filename=str(LOG_PATH),
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

# Carpetas a revisar
CARPETAS_OBJETIVO = [
    RAIZ,
    RAIZ / "facturas",
    RAIZ / "uploads",
    RAIZ / "temp",
]

# Solo borrar estas extensiones
EXTENSIONES = {".jpg", ".jpeg", ".png", ".pdf"}

# Antiguedad maxima en horas
HORAS_MAX = 24


def limpiar():
    ahora   = time.time()
    limite  = ahora - (HORAS_MAX * 3600)
    borrados = 0
    errores  = 0

    logging.info(f"=== Inicio limpieza. Borrando archivos de mas de {HORAS_MAX}h ===")

    for carpeta in CARPETAS_OBJETIVO:
        if not carpeta.exists():
            continue

        for archivo in carpeta.iterdir():
            if not archivo.is_file():
                continue
            if archivo.suffix.lower() not in EXTENSIONES:
                continue

            try:
                mtime = archivo.stat().st_mtime
                if mtime < limite:
                    archivo.unlink()
                    borrados += 1
                    logging.info(f"Borrado: {archivo.name}")
            except Exception as e:
                errores += 1
                logging.error(f"Error borrando {archivo}: {e}")

    logging.info(f"=== Fin limpieza: {borrados} borrados, {errores} errores ===")
    print(f"[{datetime.now():%Y-%m-%d %H:%M}] Limpieza: {borrados} archivos borrados, {errores} errores.")


if __name__ == "__main__":
    limpiar()

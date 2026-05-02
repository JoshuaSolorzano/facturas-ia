"""
Configuracion de Celery con Redis como broker y backend.
"""
import os
from celery import Celery
from dotenv import load_dotenv

load_dotenv()

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

celery_app = Celery(
    "facturas_ia",
    broker=REDIS_URL,
    backend=REDIS_URL,
    include=["services.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="America/La_Paz",
    enable_utc=True,
    # Cada tarea expira de Redis a las 24h de completarse
    result_expires=86400,
    # No prefetch mas de 1 tarea por worker para distribucion justa
    worker_prefetch_multiplier=1,
    task_acks_late=True,
)

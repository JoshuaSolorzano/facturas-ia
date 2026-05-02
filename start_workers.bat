@echo off
echo Iniciando Celery workers (12 concurrentes)...
echo.
echo Asegurate de que Redis este corriendo antes de continuar.
echo.

cd /d "%~dp0"

.venv\Scripts\celery -A services.celery_app:celery_app worker ^
    --concurrency=12 ^
    --loglevel=info ^
    --logfile=logs/celery.log ^
    -n worker@%%h

pause

@echo off
REM Instala la tarea de limpieza diaria a las 3:00 AM en el Programador de Tareas de Windows.
REM Ejecutar este .bat UNA SOLA VEZ como Administrador.

SET PROYECTO=%~dp0..
SET PYTHON=%PROYECTO%\.venv\Scripts\python.exe
SET SCRIPT=%PROYECTO%\tasks\limpiar_imagenes.py

SCHTASKS /CREATE /TN "FacturasIA_LimpiezaImagenes" ^
  /TR "\"%PYTHON%\" \"%SCRIPT%\"" ^
  /SC DAILY /ST 03:00 ^
  /RU SYSTEM ^
  /F

IF %ERRORLEVEL% EQU 0 (
    echo Tarea instalada correctamente: FacturasIA_LimpiezaImagenes
    echo Se ejecutara todos los dias a las 03:00 AM
) ELSE (
    echo ERROR al instalar la tarea. Ejecuta este script como Administrador.
)
pause

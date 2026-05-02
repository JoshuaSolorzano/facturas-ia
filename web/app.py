"""
Servidor web FastAPI — FacturasIA
Iniciar: uvicorn web.app:app --reload --port 8000
"""
import os
import re
import sys
import shutil
import logging
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import FastAPI, Request, Form, UploadFile, File, Depends, Body
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse, JSONResponse
from typing import List
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from sqlalchemy import text

from models.base import SessionLocal
from services.auth import login_usuario, login_super_admin
from services import quota
from services.exportar_siat import generar_libro
from processor import get_images, es_xml
from extractor import extract
from extractor_xml import extract_xml
from db import (insert_factura, insert_items, update_factura,
                insert_factura_pendiente, aprobar_pendiente, rechazar_pendiente)
from services.tasks import crear_job, obtener_job, _agregar_resultado, _job_key
from services.sin_validator import validar_nit_async
import threading

# ── Config ────────────────────────────────────────────────────────────────────
SECRET_KEY = os.getenv("SECRET_KEY")
if not SECRET_KEY:
    raise RuntimeError("SECRET_KEY no definida en .env — agrega SECRET_KEY=<valor_aleatorio>")
UPLOAD_DIR        = Path("uploads")
UPLOAD_DIR.mkdir(exist_ok=True)
PENDIENTES_DIR    = Path("uploads/pendientes")
PENDIENTES_DIR.mkdir(exist_ok=True)
ORIGINALES_DIR    = Path("uploads/originales")
ORIGINALES_DIR.mkdir(exist_ok=True)

os.makedirs("logs", exist_ok=True)
logging.basicConfig(
    filename="logs/errors.log",
    level=logging.ERROR,
    format="%(asctime)s %(levelname)s %(message)s"
)

BASE_DIR   = Path(__file__).resolve().parent
TEMPLATES  = Jinja2Templates(directory=str(BASE_DIR / "templates"))

app = FastAPI(title="FacturasIA")
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY, max_age=28800)  # 8 horas
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


# ── Helpers de sesion ─────────────────────────────────────────────────────────

def get_usuario(request: Request):
    return request.session.get("usuario")

def get_admin(request: Request):
    return request.session.get("admin")

def require_usuario(request: Request):
    u = get_usuario(request)
    if not u:
        return None
    return u


def empresa_activa_id(request: Request) -> int:
    """
    Retorna el empresa_id activo para el usuario.
    Si tiene empresa_activa en sesión (está operando una sub-empresa), usa ese.
    Si no, usa su empresa_id de base.
    """
    u = get_usuario(request)
    if not u:
        return None
    return request.session.get("empresa_activa_id") or u["empresa_id"]


def empresa_activa_nombre(request: Request) -> str:
    """Retorna el nombre de la empresa activa."""
    u = get_usuario(request)
    return request.session.get("empresa_activa_nombre") or (u.get("empresa_nombre", "") if u else "")

def require_admin(request: Request):
    a = get_admin(request)
    if not a:
        return None
    return a


# ── PRECIOS (público) ─────────────────────────────────────────────────────────

@app.get("/precios", response_class=HTMLResponse)
async def precios(request: Request):
    with SessionLocal() as db:
        planes = db.execute(text("""
            SELECT id, nombre, facturas_incluidas, precio_mensual_bs
            FROM planes WHERE activo = true ORDER BY precio_mensual_bs ASC
        """)).fetchall()
    return TEMPLATES.TemplateResponse("precios.html", {
        "request": request,
        "usuario": get_usuario(request),
        "admin":   get_admin(request),
        "planes":  planes,
    })


# ── LOGIN / LOGOUT ────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def root(request: Request):
    if get_usuario(request):
        return RedirectResponse("/dashboard", status_code=302)
    if get_admin(request):
        return RedirectResponse("/admin", status_code=302)
    return RedirectResponse("/login", status_code=302)


@app.get("/login", response_class=HTMLResponse)
async def login_get(request: Request):
    if get_usuario(request):
        return RedirectResponse("/dashboard", status_code=302)
    return TEMPLATES.TemplateResponse("login.html", {"request": request, "error": None})


@app.post("/login", response_class=HTMLResponse)
async def login_post(request: Request, email: str = Form(...), password: str = Form(...)):
    # Intentar login de usuario empresa
    usuario = login_usuario(email, password)
    if usuario:
        request.session["usuario"] = usuario
        return RedirectResponse("/dashboard", status_code=302)

    # Intentar login de super admin
    admin = login_super_admin(email, password)
    if admin:
        request.session["admin"] = admin
        return RedirectResponse("/admin", status_code=302)

    return TEMPLATES.TemplateResponse("login.html", {
        "request": request,
        "error": "Email o contraseña incorrectos"
    })


@app.get("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=302)


# ── DASHBOARD ─────────────────────────────────────────────────────────────────

@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request):
    usuario = require_usuario(request)
    if not usuario:
        return RedirectResponse("/login", status_code=302)

    empresa_id = empresa_activa_id(request)
    hoy = date.today()

    # Calcular inicio de semana actual (lunes) y semana pasada
    from datetime import timedelta
    inicio_semana     = hoy - timedelta(days=hoy.weekday())
    inicio_sem_pasada = inicio_semana - timedelta(days=7)
    fin_sem_pasada    = inicio_semana - timedelta(days=1)

    with SessionLocal() as db:
        # Ultimas 5 facturas
        recientes = db.execute(text("""
            SELECT numero_factura, fecha_factura, proveedor, cliente,
                   total, tipo_factura, es_excedente
            FROM facturas
            WHERE empresa_id = :eid
            ORDER BY fecha_proceso DESC
            LIMIT 5
        """), {"eid": empresa_id}).fetchall()

        # Totales del mes + IVA crédito fiscal de compras
        totales = db.execute(text("""
            SELECT
                COALESCE(SUM(CASE WHEN tipo_factura='compras' THEN total ELSE 0 END), 0) AS total_compras,
                COALESCE(SUM(CASE WHEN tipo_factura='ventas'  THEN total ELSE 0 END), 0) AS total_ventas,
                COALESCE(SUM(CASE WHEN tipo_factura='compras' THEN iva   ELSE 0 END), 0) AS iva_compras,
                COALESCE(SUM(CASE WHEN tipo_factura='ventas'  THEN iva   ELSE 0 END), 0) AS iva_ventas,
                COUNT(*)                                                                   AS total_facturas,
                COUNT(CASE WHEN tipo_factura='compras' THEN 1 END)                        AS n_compras,
                COUNT(CASE WHEN tipo_factura='ventas'  THEN 1 END)                        AS n_ventas,
                COUNT(CASE WHEN COALESCE(confianza, 100) < 50 THEN 1 END)                AS n_baja_confianza
            FROM facturas
            WHERE empresa_id = :eid
              AND EXTRACT(YEAR  FROM fecha_proceso) = :anio
              AND EXTRACT(MONTH FROM fecha_proceso) = :mes
        """), {"eid": empresa_id, "anio": hoy.year, "mes": hoy.month}).fetchone()

        # Actividad: semana actual vs semana pasada
        actividad = db.execute(text("""
            SELECT
                COUNT(CASE WHEN fecha_proceso >= :ini_actual
                            AND tipo_factura='compras' THEN 1 END) AS compras_esta_semana,
                COUNT(CASE WHEN fecha_proceso >= :ini_actual
                            AND tipo_factura='ventas'  THEN 1 END) AS ventas_esta_semana,
                COUNT(CASE WHEN fecha_proceso >= :ini_pasada
                            AND fecha_proceso <= :fin_pasada
                            AND tipo_factura='compras' THEN 1 END) AS compras_sem_pasada,
                COUNT(CASE WHEN fecha_proceso >= :ini_pasada
                            AND fecha_proceso <= :fin_pasada
                            AND tipo_factura='ventas'  THEN 1 END) AS ventas_sem_pasada
            FROM facturas
            WHERE empresa_id = :eid
        """), {
            "eid":        empresa_id,
            "ini_actual": inicio_semana,
            "ini_pasada": inicio_sem_pasada,
            "fin_pasada": fin_sem_pasada,
        }).fetchone()

        # Paquetes activos para mostrar en dashboard
        paquetes = db.execute(text("""
            SELECT nombre, facturas_total, facturas_usadas,
                   fecha_expira,
                   (facturas_total - facturas_usadas) AS restantes,
                   (fecha_expira - CURRENT_DATE)      AS dias_restantes
            FROM paquetes
            WHERE empresa_id = :eid
              AND activo = TRUE
              AND fecha_expira >= CURRENT_DATE
              AND facturas_usadas < facturas_total
            ORDER BY fecha_compra ASC, id ASC
        """), {"eid": empresa_id}).fetchall()

        # Pendientes sin revisar hace más de 24h
        from datetime import datetime, timedelta as td
        hace_24h = datetime.now() - td(hours=24)
        pendientes_viejos = db.execute(text("""
            SELECT COUNT(*) AS n,
                   MIN(creado_en) AS mas_antiguo
            FROM facturas_pendientes
            WHERE empresa_id = :eid
              AND estado = 'pendiente'
              AND creado_en <= :hace_24h
        """), {"eid": empresa_id, "hace_24h": hace_24h}).fetchone()

        # IVA mensual para grafico del año actual
        iva_por_mes = db.execute(text("""
            SELECT
                EXTRACT(MONTH FROM fecha_proceso)::int AS mes,
                COALESCE(SUM(CASE WHEN tipo_factura='compras' THEN iva ELSE 0 END), 0) AS iva_compras,
                COALESCE(SUM(CASE WHEN tipo_factura='ventas'  THEN iva ELSE 0 END), 0) AS iva_ventas
            FROM facturas
            WHERE empresa_id = :eid
              AND EXTRACT(YEAR FROM fecha_proceso) = :anio
            GROUP BY 1
            ORDER BY 1
        """), {"eid": empresa_id, "anio": hoy.year}).fetchall()

    # Construir lista de 12 dicts para el grafico IVA mensual del dashboard
    iva_mes_dict = {r.mes: r for r in iva_por_mes}

    class IVAMes:
        def __init__(self, mes, iva_compras=0, iva_ventas=0):
            self.mes = mes
            self.iva_compras = float(iva_compras)
            self.iva_ventas  = float(iva_ventas)

    grafico_iva = []
    for m in range(1, 13):
        if m in iva_mes_dict:
            r = iva_mes_dict[m]
            grafico_iva.append(IVAMes(m, r.iva_compras, r.iva_ventas))
        else:
            grafico_iva.append(IVAMes(m))

    cuota = quota.resumen_cuota(empresa_id)
    pct   = round((cuota["facturas_usadas"] / cuota["facturas_total"] * 100)
                  if cuota["facturas_total"] > 0 else 0)

    # Variacion semana: diferencia absoluta compras + ventas
    total_esta  = (actividad.compras_esta_semana or 0) + (actividad.ventas_esta_semana or 0)
    total_pasada = (actividad.compras_sem_pasada or 0) + (actividad.ventas_sem_pasada or 0)
    var_semana  = total_esta - total_pasada

    # Sub-empresas del usuario (para selector)
    with SessionLocal() as db:
        subempresas = db.execute(text("""
            SELECT id, nombre FROM empresas
            WHERE empresa_padre_id = :eid
              AND activa = TRUE
            ORDER BY nombre
        """), {"eid": usuario["empresa_id"]}).fetchall()

    return TEMPLATES.TemplateResponse("dashboard.html", {
        "request":          request,
        "usuario":          usuario,
        "cuota":            cuota,
        "paquetes":         paquetes,
        "recientes":        recientes,
        "totales":          totales,
        "actividad":        actividad,
        "var_semana":       var_semana,
        "pct_cuota":        pct,
        "mes_actual":       hoy.strftime("%B %Y"),
        "hoy":              hoy,
        "subempresas":      subempresas,
        "empresa_activa_id":   empresa_id,
        "empresa_activa_nombre": empresa_activa_nombre(request),
        "grafico_iva":         grafico_iva,
        "pendientes_viejos_n": int(pendientes_viejos.n) if pendientes_viejos else 0,
        "pendientes_viejos_desde": pendientes_viejos.mas_antiguo if pendientes_viejos else None,
    })


# ── PROCESAR FACTURA ──────────────────────────────────────────────────────────

@app.get("/procesar", response_class=HTMLResponse)
async def procesar_get(request: Request):
    usuario = require_usuario(request)
    if not usuario:
        return RedirectResponse("/login", status_code=302)
    empresa_id = empresa_activa_id(request)
    cuota = quota.resumen_cuota(empresa_id)
    return TEMPLATES.TemplateResponse("procesar.html", {
        "request": request, "usuario": usuario, "resultado": None,
        "empresa_activa_nombre": empresa_activa_nombre(request),
        "cuota": cuota,
    })


@app.post("/procesar", response_class=HTMLResponse)
async def procesar_post(
    request: Request,
    archivo: UploadFile = File(...),
    tipo: str = Form("compras"),
):
    usuario = require_usuario(request)
    if not usuario:
        return RedirectResponse("/login", status_code=302)

    empresa_id = empresa_activa_id(request)
    usuario_id = usuario["id"]

    # Validar tipo
    if tipo not in ("compras", "ventas"):
        tipo = "compras"

    cuota_resumen = quota.resumen_cuota(empresa_id)

    # Validar extension
    ext = Path(archivo.filename).suffix.lower()
    if ext not in (".jpg", ".jpeg", ".png", ".pdf", ".xml"):
        return TEMPLATES.TemplateResponse("procesar.html", {
            "request": request, "usuario": usuario, "resultado": None,
            "error": "Solo se permiten archivos JPG, PNG, PDF o XML",
            "empresa_activa_nombre": empresa_activa_nombre(request),
            "cuota": cuota_resumen,
        })

    # Verificar cuota
    try:
        cuota_info = quota.verificar_y_consumir(empresa_id)
    except quota.EmpresaInactivaError:
        return TEMPLATES.TemplateResponse("procesar.html", {
            "request": request, "usuario": usuario, "resultado": None,
            "error": "Tu empresa esta desactivada. Contacta al administrador.",
            "empresa_activa_nombre": empresa_activa_nombre(request),
            "cuota": cuota_resumen,
        })
    except quota.SinCuotaError:
        return TEMPLATES.TemplateResponse("procesar.html", {
            "request": request, "usuario": usuario, "resultado": None,
            "error": f"Sin saldo de facturas. Tienes 0 facturas disponibles. Contacta al administrador para recargar tu cuenta.",
            "empresa_activa_nombre": empresa_activa_nombre(request),
            "cuota": cuota_resumen,
        })

    paquete_id   = cuota_info["paquete_id"]
    es_excedente = cuota_info["es_excedente"]
    costo_bs     = cuota_info["costo_bs"]

    # Guardar archivo temporalmente (nombre saneado para evitar path traversal y colisiones)
    import uuid as _uuid
    ext_safe = Path(archivo.filename).suffix.lower()
    tmp_path = UPLOAD_DIR / f"tmp_{empresa_id}_{_uuid.uuid4().hex}{ext_safe}"
    with open(tmp_path, "wb") as f:
        shutil.copyfileobj(archivo.file, f)

    try:
        try:
            if es_xml(str(tmp_path)):
                data = extract_xml(str(tmp_path))
            else:
                images = get_images(str(tmp_path))
                data = extract(images)
        except Exception:
            quota.revertir_consumo(empresa_id, paquete_id=paquete_id)
            tmp_path.unlink(missing_ok=True)
            raise
        data["archivo_origen"] = archivo.filename

        # Mover archivo a carpeta de pendientes (permanente hasta aprobación)
        import uuid as _uuid2
        pend_dir = PENDIENTES_DIR / str(empresa_id)
        pend_dir.mkdir(exist_ok=True)
        archivo_pendiente = pend_dir / f"{_uuid2.uuid4().hex}{ext_safe}"
        shutil.move(str(tmp_path), str(archivo_pendiente))
        tmp_path = None  # ya movido, no borrar en finally

        pendiente_id = insert_factura_pendiente(
            data,
            empresa_id=empresa_id,
            usuario_id=usuario_id,
            tipo_factura=tipo,
            archivo_path=str(archivo_pendiente),
            paquete_id=paquete_id,
            es_excedente=es_excedente,
        )

        resultado = {
            "ok":             True,
            "pendiente":      True,
            "pendiente_id":   pendiente_id,
            "numero_factura": data.get("numero_factura"),
            "fecha_factura":  data.get("fecha_factura"),
            "proveedor":      data.get("proveedor"),
            "nit_proveedor":  data.get("nit_proveedor"),
            "cliente":        data.get("cliente"),
            "subtotal":       data.get("subtotal"),
            "iva":            data.get("iva"),
            "total":          data.get("total"),
            "tipo":           tipo,
            "es_excedente":   es_excedente,
            "costo_bs":       costo_bs,
            "n_items":             len(data.get("items") or []),
            "confianza":           data.get("confianza", 100),
            "codigo_autorizacion": data.get("codigo_autorizacion"),
        }
    except Exception as e:
        logging.exception(f"Error procesando {archivo.filename}")
        resultado = {"ok": False, "error": str(e)}
    finally:
        if tmp_path is not None:
            Path(tmp_path).unlink(missing_ok=True)

    cuota_post = quota.resumen_cuota(empresa_id)
    return TEMPLATES.TemplateResponse("procesar.html", {
        "request": request, "usuario": usuario, "resultado": resultado,
        "empresa_activa_nombre": empresa_activa_nombre(request),
        "cuota": cuota_post,
    })


# ── PROCESAR MASIVO (thread directo, sin Celery) ──────────────────────────────

def _worker_masivo(job_id: str, archivos_datos: list, empresa_id: int,
                   usuario_id: int, tipo: str):
    """Procesa cada archivo y guarda en facturas_pendientes para revisión."""
    import tempfile, uuid as _uuid_w
    from services.tasks import _agregar_resultado
    for nombre, contenido in archivos_datos:
        tmp_path = None
        paquete_id = None
        try:
            cuota_info = quota.verificar_y_consumir(empresa_id)
            paquete_id = cuota_info["paquete_id"]

            ext = Path(nombre).suffix.lower()
            with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as f:
                f.write(contenido)
                tmp_path = f.name

            if es_xml(tmp_path):
                data = extract_xml(tmp_path)
            else:
                images = get_images(tmp_path)
                data = extract(images)

            data["archivo_origen"] = nombre

            # Mover a pendientes en vez de guardar directamente
            pend_dir = PENDIENTES_DIR / str(empresa_id)
            pend_dir.mkdir(exist_ok=True)
            archivo_pendiente = pend_dir / f"{_uuid_w.uuid4().hex}{ext}"
            shutil.move(tmp_path, str(archivo_pendiente))
            tmp_path = None  # ya movido

            pendiente_id = insert_factura_pendiente(
                data,
                empresa_id=empresa_id,
                usuario_id=usuario_id,
                tipo_factura=tipo,
                archivo_path=str(archivo_pendiente),
                paquete_id=paquete_id,
                es_excedente=cuota_info["es_excedente"],
            )

            _agregar_resultado(job_id, {
                "nombre":         nombre,
                "ok":             True,
                "pendiente":      True,
                "pendiente_id":   pendiente_id,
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
            logging.exception(f"Error procesando {nombre}")
            _agregar_resultado(job_id, {
                "nombre": nombre, "ok": False, "error": str(exc)
            }, exito=False)
        finally:
            if tmp_path:
                Path(tmp_path).unlink(missing_ok=True)


@app.post("/procesar-masivo")
async def procesar_masivo(
    request: Request,
    archivos: List[UploadFile] = File(...),
    tipo: str = Form("compras"),
):
    import uuid

    usuario = require_usuario(request)
    if not usuario:
        return JSONResponse({"error": "No autenticado"}, status_code=401)

    empresa_id = empresa_activa_id(request)
    usuario_id = usuario["id"]

    if tipo not in ("compras", "ventas"):
        tipo = "compras"

    EXTS_VALIDAS = {".jpg", ".jpeg", ".png", ".pdf", ".xml"}
    validos = []
    invalidos = []
    for archivo in archivos:
        ext = Path(archivo.filename).suffix.lower()
        if ext in EXTS_VALIDAS:
            contenido = await archivo.read()
            validos.append((archivo.filename, contenido))
        else:
            invalidos.append(archivo.filename)

    if not validos:
        return JSONResponse({"error": "Ningun archivo valido en la seleccion"}, status_code=400)

    cuota_resumen = quota.resumen_cuota(empresa_id)
    if not cuota_resumen["tiene_saldo"]:
        return JSONResponse({"error": "Sin saldo de facturas. Contacta al administrador."}, status_code=400)
    if cuota_resumen["facturas_disponibles"] < len(validos):
        return JSONResponse({
            "error": f"Saldo insuficiente. Tienes {cuota_resumen['facturas_disponibles']} facturas disponibles pero intentas procesar {len(validos)}."
        }, status_code=400)

    job_id = str(uuid.uuid4())
    crear_job(job_id, total=len(validos), empresa_id=empresa_id,
              usuario_id=usuario_id, tipo=tipo)

    # Lanzar procesamiento en thread — sin Celery
    t = threading.Thread(
        target=_worker_masivo,
        args=(job_id, validos, empresa_id, usuario_id, tipo),
        daemon=True,
    )
    t.start()

    return JSONResponse({
        "job_id":    job_id,
        "total":     len(validos),
        "invalidos": invalidos,
    })


@app.get("/job/{job_id}")
async def job_status(job_id: str, request: Request):
    """Polling endpoint: devuelve el progreso actual del job."""
    usuario = require_usuario(request)
    if not usuario:
        return JSONResponse({"error": "No autenticado"}, status_code=401)

    job = obtener_job(job_id)
    if not job:
        return JSONResponse({"error": "Job no encontrado"}, status_code=404)

    return JSONResponse(job)


# ── HISTORIAL ─────────────────────────────────────────────────────────────────

@app.get("/historial", response_class=HTMLResponse)
async def historial(
    request: Request,
    mes: int = None, anio: int = None,
    buscar: str = None,
    tipo: str = None,
    confianza_filtro: str = None,
    monto_min: float = None,
    monto_max: float = None,
):
    usuario = require_usuario(request)
    if not usuario:
        return RedirectResponse("/login", status_code=302)

    hoy  = date.today()
    mes  = mes  or hoy.month
    anio = anio or hoy.year

    # Validar rango
    if not (1 <= mes <= 12):
        mes = hoy.month
    if not (2000 <= anio <= 2100):
        anio = hoy.year

    # Validar filtros
    if tipo not in ("compras", "ventas"):
        tipo = None
    if confianza_filtro not in ("baja", "media", "alta"):
        confianza_filtro = None

    empresa_id = empresa_activa_id(request)

    with SessionLocal() as db:
        params = {"eid": empresa_id, "anio": anio, "mes": mes}
        filtros = ""

        if buscar:
            filtros += """
              AND (LOWER(proveedor) LIKE LOWER('%' || :buscar || '%')
                   OR LOWER(cliente)   LIKE LOWER('%' || :buscar || '%')
                   OR nit_proveedor    LIKE '%' || :buscar || '%'
                   OR nit_cliente      LIKE '%' || :buscar || '%')
            """
            params["buscar"] = buscar

        if tipo:
            filtros += " AND tipo_factura = :tipo"
            params["tipo"] = tipo

        if confianza_filtro == "baja":
            filtros += " AND (confianza IS NULL OR confianza < 50)"
        elif confianza_filtro == "media":
            filtros += " AND confianza >= 50 AND confianza < 80"
        elif confianza_filtro == "alta":
            filtros += " AND confianza >= 80"

        if monto_min is not None:
            filtros += " AND total >= :monto_min"
            params["monto_min"] = monto_min
        if monto_max is not None:
            filtros += " AND total <= :monto_max"
            params["monto_max"] = monto_max

        rows = db.execute(text(f"""
            SELECT id, numero_factura, fecha_factura, nit_proveedor, nit_cliente, proveedor,
                   cliente, subtotal, iva, total, tipo_factura, es_excedente,
                   es_duplicado, confianza, fecha_proceso, codigo_autorizacion,
                   archivo_path, nit_validado
            FROM facturas
            WHERE empresa_id = :eid
              AND EXTRACT(YEAR  FROM fecha_proceso) = :anio
              AND EXTRACT(MONTH FROM fecha_proceso) = :mes
              {filtros}
            ORDER BY fecha_proceso DESC
        """), params).fetchall()

        baja_confianza = sum(1 for r in rows if (r.confianza or 100) < 50)

        totales = db.execute(text(f"""
            SELECT
                COALESCE(SUM(CASE WHEN tipo_factura='compras' THEN total ELSE 0 END), 0) AS tc,
                COALESCE(SUM(CASE WHEN tipo_factura='ventas'  THEN total ELSE 0 END), 0) AS tv,
                COUNT(*) AS n
            FROM facturas
            WHERE empresa_id = :eid
              AND EXTRACT(YEAR  FROM fecha_proceso) = :anio
              AND EXTRACT(MONTH FROM fecha_proceso) = :mes
              {filtros}
        """), params).fetchone()

    ctx = {
        "request":           request,
        "facturas":          rows,
        "totales":           totales,
        "mes":               mes,
        "anio":              anio,
        "baja_confianza":    baja_confianza,
        "buscar":            buscar or "",
        "tipo":              tipo or "",
        "confianza_filtro":  confianza_filtro or "",
        "monto_min":         monto_min,
        "monto_max":         monto_max,
    }

    # Si es request HTMX solo devolver fragmento de tabla
    if request.headers.get("HX-Request"):
        return TEMPLATES.TemplateResponse("_tabla_facturas.html", ctx)

    ctx.update({
        "usuario":               usuario,
        "hoy":                   hoy,
        "empresa_activa_nombre": empresa_activa_nombre(request),
        "baja_confianza":        baja_confianza,
    })
    return TEMPLATES.TemplateResponse("historial.html", ctx)


# ── EXPORTAR EXCEL ────────────────────────────────────────────────────────────

@app.get("/exportar", response_class=HTMLResponse)
async def exportar_page(request: Request, mes: int = None, anio: int = None):
    """Muestra la pagina de exportacion con aviso de duplicados antes de descargar."""
    usuario = require_usuario(request)
    if not usuario:
        return RedirectResponse("/login", status_code=302)

    hoy  = date.today()
    mes  = mes  or hoy.month
    anio = anio or hoy.year

    # Validar rango
    if not (1 <= mes <= 12):
        mes = hoy.month
    if not (2000 <= anio <= 2100):
        anio = hoy.year

    empresa_id = empresa_activa_id(request)

    # Contar duplicados del periodo para mostrar aviso
    with SessionLocal() as db:
        row = db.execute(text("""
            SELECT COUNT(*) AS total
            FROM facturas
            WHERE empresa_id = :eid
              AND es_duplicado = TRUE
              AND EXTRACT(YEAR  FROM fecha_proceso) = :anio
              AND EXTRACT(MONTH FROM fecha_proceso) = :mes
        """), {"eid": empresa_id, "anio": anio, "mes": mes}).fetchone()
        duplicados = int(row.total) if row else 0

    return TEMPLATES.TemplateResponse("exportar.html", {
        "request":               request,
        "usuario":               usuario,
        "mes":                   mes,
        "anio":                  anio,
        "duplicados":            duplicados,
        "empresa_activa_nombre": empresa_activa_nombre(request),
    })


@app.get("/exportar/descargar")
async def exportar_descargar(request: Request, mes: int = None, anio: int = None, tipo: str = None):
    """Genera y descarga el Excel SIAT."""
    usuario = require_usuario(request)
    if not usuario:
        return RedirectResponse("/login", status_code=302)

    hoy  = date.today()
    mes  = mes  or hoy.month
    anio = anio or hoy.year

    # Validar rango de mes y año
    if not (1 <= mes <= 12):
        mes = hoy.month
    if not (2000 <= anio <= 2100):
        anio = hoy.year

    empresa_id     = empresa_activa_id(request)
    nombre_empresa = re.sub(r"[^\w]", "_", empresa_activa_nombre(request))
    sufijo_tipo    = f"_{tipo}" if tipo in ("compras", "ventas") else ""
    archivo        = f"SIAT_{nombre_empresa}_{anio}_{mes:02d}{sufijo_tipo}.xlsx"
    ruta           = str(UPLOAD_DIR / archivo)

    try:
        ruta, _ = generar_libro(empresa_id, anio, mes, ruta, filtro_tipo=tipo if tipo in ("compras", "ventas") else None)
    except Exception as e:
        logging.exception("Error generando libro SIAT")
        return HTMLResponse(f"<p>Error generando el Excel: {e}</p>", status_code=500)

    from starlette.background import BackgroundTask
    return FileResponse(
        ruta,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=archivo,
        background=BackgroundTask(lambda: Path(ruta).unlink(missing_ok=True)),
    )


# ── ELIMINAR FACTURA ──────────────────────────────────────────────────────────

@app.delete("/factura/{factura_id}")
async def eliminar_factura(request: Request, factura_id: int):
    """Elimina una factura y sus items. Solo si pertenece a la empresa activa."""
    usuario = require_usuario(request)
    if not usuario:
        return HTMLResponse("", status_code=401)

    empresa_id = empresa_activa_id(request)

    with SessionLocal() as db:
        # Verificar que la factura pertenece a la empresa activa
        factura = db.execute(text(
            "SELECT id FROM facturas WHERE id = :fid AND empresa_id = :eid"
        ), {"fid": factura_id, "eid": empresa_id}).fetchone()

        if not factura:
            return HTMLResponse("", status_code=404)

        db.execute(text("DELETE FROM factura_items WHERE factura_id = :fid"), {"fid": factura_id})
        db.execute(text("DELETE FROM facturas WHERE id = :fid AND empresa_id = :eid"),
                   {"fid": factura_id, "eid": empresa_id})
        db.commit()

    return HTMLResponse("", status_code=200)


# ── EDITAR FACTURA ─────────────────────────────────────────────────────────────

@app.patch("/factura/{factura_id}")
async def editar_factura(request: Request, factura_id: int, datos: dict = Body(...)):
    """Edita campos de una factura. Solo si pertenece a la empresa activa."""
    usuario = require_usuario(request)
    if not usuario:
        return JSONResponse({"ok": False, "detail": "No autenticado"}, status_code=401)

    empresa_id = empresa_activa_id(request)

    with SessionLocal() as db:
        # Verificar que la factura pertenece a la empresa activa
        factura = db.execute(text(
            "SELECT id FROM facturas WHERE id = :fid AND empresa_id = :eid"
        ), {"fid": factura_id, "eid": empresa_id}).fetchone()

        if not factura:
            return JSONResponse({"ok": False, "detail": "Factura no encontrada"}, status_code=404)

        # Validar tipo_factura
        tipo = datos.get("tipo_factura", "compras")
        if tipo not in ("compras", "ventas"):
            tipo = "compras"

        # Validar valores numericos
        try:
            total = float(datos.get("total", 0) or 0)
            iva   = float(datos.get("iva", 0) or 0)
        except (ValueError, TypeError):
            return JSONResponse({"ok": False, "detail": "Total e IVA deben ser numericos"}, status_code=400)

        # Validar subtotal
        try:
            subtotal = float(datos.get("subtotal", 0) or 0)
        except (ValueError, TypeError):
            subtotal = 0.0

        cod_autorizacion = datos.get("codigo_autorizacion") or None

        # Para compras: guardar en nit_proveedor/proveedor. Para ventas: en nit_cliente/cliente
        if tipo == "compras":
            db.execute(text("""
                UPDATE facturas SET
                    numero_factura      = :nf,
                    nit_proveedor       = :nit,
                    proveedor           = :nombre,
                    fecha_factura       = :fecha,
                    subtotal            = :subtotal,
                    total               = :total,
                    iva                 = :iva,
                    codigo_autorizacion = :cod,
                    tipo_factura        = :tipo,
                    confianza           = 100
                WHERE id = :fid AND empresa_id = :eid
            """), {
                "nf": datos.get("numero_factura"), "nit": datos.get("nit_proveedor"),
                "nombre": datos.get("proveedor"), "fecha": datos.get("fecha_factura") or None,
                "subtotal": subtotal, "total": total, "iva": iva, "cod": cod_autorizacion,
                "tipo": tipo, "fid": factura_id, "eid": empresa_id,
            })
        else:
            db.execute(text("""
                UPDATE facturas SET
                    numero_factura      = :nf,
                    nit_cliente         = :nit,
                    cliente             = :nombre,
                    fecha_factura       = :fecha,
                    subtotal            = :subtotal,
                    total               = :total,
                    iva                 = :iva,
                    codigo_autorizacion = :cod,
                    tipo_factura        = :tipo,
                    confianza           = 100
                WHERE id = :fid AND empresa_id = :eid
            """), {
                "nf": datos.get("numero_factura"), "nit": datos.get("nit_cliente"),
                "nombre": datos.get("cliente"), "fecha": datos.get("fecha_factura") or None,
                "subtotal": subtotal, "total": total, "iva": iva, "cod": cod_autorizacion,
                "tipo": tipo, "fid": factura_id, "eid": empresa_id,
            })
        db.commit()

    return JSONResponse({"ok": True})


# ── IMAGEN ORIGINAL DE FACTURA ────────────────────────────────────────────────

@app.get("/factura/{factura_id}/imagen")
async def imagen_factura(request: Request, factura_id: int):
    """Sirve el archivo original de una factura. Solo si pertenece a la empresa activa."""
    usuario = require_usuario(request)
    if not usuario:
        return JSONResponse({"error": "No autenticado"}, status_code=401)

    empresa_id = empresa_activa_id(request)

    with SessionLocal() as db:
        row = db.execute(text(
            "SELECT archivo_path FROM facturas WHERE id = :fid AND empresa_id = :eid"
        ), {"fid": factura_id, "eid": empresa_id}).fetchone()

    if not row or not row.archivo_path:
        return JSONResponse({"error": "Imagen no disponible"}, status_code=404)

    p = Path(row.archivo_path)
    if not p.exists():
        return JSONResponse({"error": "Archivo no encontrado"}, status_code=404)

    return FileResponse(str(p))


@app.get("/pendiente/{pendiente_id}/imagen")
async def imagen_pendiente(request: Request, pendiente_id: int):
    usuario = require_usuario(request)
    if not usuario:
        return JSONResponse({"error": "No autenticado"}, status_code=401)

    empresa_id = empresa_activa_id(request)

    with SessionLocal() as db:
        row = db.execute(text(
            "SELECT archivo_path FROM facturas_pendientes WHERE id = :pid AND empresa_id = :eid"
        ), {"pid": pendiente_id, "eid": empresa_id}).fetchone()

    if not row or not row.archivo_path:
        return JSONResponse({"error": "Imagen no disponible"}, status_code=404)

    p = Path(row.archivo_path)
    if not p.exists():
        return JSONResponse({"error": "Archivo no encontrado"}, status_code=404)

    return FileResponse(str(p))


# ── REPROCESAR FACTURA ─────────────────────────────────────────────────────────

@app.post("/factura/{factura_id}/reprocesar")
async def reprocesar_factura(request: Request, factura_id: int):
    """Vuelve a extraer datos de una factura existente usando su archivo original. No consume saldo."""
    usuario = require_usuario(request)
    if not usuario:
        return JSONResponse({"ok": False, "error": "No autenticado"}, status_code=401)

    empresa_id = empresa_activa_id(request)

    with SessionLocal() as db:
        row = db.execute(text(
            "SELECT id, archivo_path, archivo_origen FROM facturas WHERE id = :fid AND empresa_id = :eid"
        ), {"fid": factura_id, "eid": empresa_id}).fetchone()

    if not row:
        return JSONResponse({"ok": False, "error": "Factura no encontrada"}, status_code=404)

    if not row.archivo_path:
        return JSONResponse({"ok": False, "error": "No hay archivo original para reprocesar"}, status_code=400)

    archivo_path = Path(row.archivo_path)
    if not archivo_path.exists():
        return JSONResponse({"ok": False, "error": "El archivo original ya no está disponible"}, status_code=400)

    try:
        if es_xml(str(archivo_path)):
            data = extract_xml(str(archivo_path))
        else:
            images = get_images(str(archivo_path))
            data = extract(images)

        data["archivo_origen"] = row.archivo_origen or archivo_path.name
        update_factura(factura_id, data)

        # Re-validar NIT en background
        validar_nit_async(factura_id, data.get("nit_proveedor") or data.get("nit_cliente"), empresa_id)

        return JSONResponse({
            "ok":             True,
            "numero_factura": data.get("numero_factura"),
            "fecha_factura":  str(data.get("fecha_factura") or ""),
            "proveedor":      data.get("proveedor"),
            "total":          data.get("total"),
            "confianza":      data.get("confianza", 100),
        })
    except Exception as e:
        logging.exception(f"Error reprocesando factura {factura_id}")
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


# ── PENDIENTES DE REVISIÓN ─────────────────────────────────────────────────────

@app.get("/pendientes", response_class=HTMLResponse)
async def pendientes_page(request: Request):
    usuario = require_usuario(request)
    if not usuario:
        return RedirectResponse("/login", status_code=302)

    empresa_id = empresa_activa_id(request)

    with SessionLocal() as db:
        rows = db.execute(text("""
            SELECT id, archivo_path, archivo_origen, tipo_factura,
                   nit_proveedor, proveedor, nit_cliente, cliente,
                   numero_factura, fecha_factura, codigo_autorizacion,
                   subtotal, iva, total, confianza, nit_validado, creado_en
            FROM facturas_pendientes
            WHERE empresa_id = :eid AND estado = 'pendiente'
            ORDER BY creado_en ASC
        """), {"eid": empresa_id}).fetchall()

    return TEMPLATES.TemplateResponse("pendientes.html", {
        "request":               request,
        "usuario":               usuario,
        "pendientes":            rows,
        "empresa_activa_nombre": empresa_activa_nombre(request),
        "cuota":                 quota.resumen_cuota(empresa_id),
    })


@app.post("/pendiente/{pendiente_id}/aprobar")
async def aprobar_pendiente_route(request: Request, pendiente_id: int):
    usuario = require_usuario(request)
    if not usuario:
        return JSONResponse({"ok": False, "error": "No autenticado"}, status_code=401)

    empresa_id = empresa_activa_id(request)

    # Verificar que pertenece a esta empresa
    with SessionLocal() as db:
        p = db.execute(text(
            "SELECT id FROM facturas_pendientes WHERE id = :pid AND empresa_id = :eid AND estado = 'pendiente'"
        ), {"pid": pendiente_id, "eid": empresa_id}).fetchone()
    if not p:
        return JSONResponse({"ok": False, "error": "Pendiente no encontrado"}, status_code=404)

    factura_id = aprobar_pendiente(pendiente_id, usuario["id"])
    if not factura_id:
        return JSONResponse({"ok": False, "error": "No se pudo aprobar"}, status_code=400)

    # Validar NIT en background
    with SessionLocal() as db:
        f = db.execute(text(
            "SELECT nit_proveedor, nit_cliente FROM facturas WHERE id = :fid"
        ), {"fid": factura_id}).fetchone()
    if f:
        nit = f.nit_proveedor or f.nit_cliente
        validar_nit_async(factura_id, nit, empresa_id)

    return JSONResponse({"ok": True, "factura_id": factura_id})


@app.post("/pendiente/{pendiente_id}/rechazar")
async def rechazar_pendiente_route(request: Request, pendiente_id: int):
    usuario = require_usuario(request)
    if not usuario:
        return JSONResponse({"ok": False, "error": "No autenticado"}, status_code=401)

    empresa_id = empresa_activa_id(request)

    resultado = rechazar_pendiente(pendiente_id, empresa_id)
    if not resultado:
        return JSONResponse({"ok": False, "error": "No encontrado"}, status_code=404)

    # Revertir cuota
    if resultado.get("paquete_id"):
        quota.revertir_consumo(empresa_id, paquete_id=resultado["paquete_id"])

    return JSONResponse({"ok": True})


@app.post("/pendiente/{pendiente_id}/editar")
async def editar_pendiente_route(request: Request, pendiente_id: int, datos: dict = Body(...)):
    """Edita los datos de una factura pendiente antes de aprobar."""
    usuario = require_usuario(request)
    if not usuario:
        return JSONResponse({"ok": False}, status_code=401)

    empresa_id = empresa_activa_id(request)

    tipo = datos.get("tipo_factura", "compras")
    if tipo not in ("compras", "ventas"):
        tipo = "compras"

    with SessionLocal() as db:
        p = db.execute(text(
            "SELECT id FROM facturas_pendientes WHERE id = :pid AND empresa_id = :eid AND estado = 'pendiente'"
        ), {"pid": pendiente_id, "eid": empresa_id}).fetchone()
        if not p:
            return JSONResponse({"ok": False, "error": "No encontrado"}, status_code=404)

        db.execute(text("""
            UPDATE facturas_pendientes SET
                numero_factura      = :nf,
                nit_proveedor       = CASE WHEN :tipo = 'compras' THEN :nit ELSE NULL END,
                proveedor           = CASE WHEN :tipo = 'compras' THEN :nombre ELSE NULL END,
                nit_cliente         = CASE WHEN :tipo = 'ventas'  THEN :nit ELSE NULL END,
                cliente             = CASE WHEN :tipo = 'ventas'  THEN :nombre ELSE NULL END,
                fecha_factura       = :fecha,
                subtotal            = :subtotal,
                iva                 = :iva,
                total               = :total,
                codigo_autorizacion = :cod,
                tipo_factura        = :tipo,
                confianza           = 100
            WHERE id = :pid
        """), {
            "pid":     pendiente_id,
            "nf":      datos.get("numero_factura"),
            "nit":     datos.get("nit_proveedor") or datos.get("nit_cliente"),
            "nombre":  datos.get("proveedor") or datos.get("cliente"),
            "fecha":   datos.get("fecha_factura") or None,
            "subtotal": float(datos.get("subtotal") or 0),
            "iva":      float(datos.get("iva") or 0),
            "total":    float(datos.get("total") or 0),
            "cod":      datos.get("codigo_autorizacion") or None,
            "tipo":     tipo,
        })
        db.commit()

    return JSONResponse({"ok": True})


# ── CONTAR PENDIENTES (para el nav badge) ─────────────────────────────────────

@app.get("/pendientes/count")
async def contar_pendientes(request: Request):
    usuario = require_usuario(request)
    if not usuario:
        return JSONResponse({"count": 0})
    empresa_id = empresa_activa_id(request)
    with SessionLocal() as db:
        row = db.execute(text(
            "SELECT COUNT(*) AS n FROM facturas_pendientes WHERE empresa_id = :eid AND estado = 'pendiente'"
        ), {"eid": empresa_id}).fetchone()
    return JSONResponse({"count": int(row.n) if row else 0})


# ── REPORTE IVA ────────────────────────────────────────────────────────────────

@app.get("/reporte-iva", response_class=HTMLResponse)
async def reporte_iva(request: Request, anio: int = None):
    usuario = require_usuario(request)
    if not usuario:
        return RedirectResponse("/login", status_code=302)

    hoy = date.today()
    anio = anio or hoy.year
    if not (2000 <= anio <= 2100):
        anio = hoy.year
    empresa_id = empresa_activa_id(request)

    with SessionLocal() as db:
        # Años disponibles
        anios_rows = db.execute(text("""
            SELECT DISTINCT EXTRACT(YEAR FROM fecha_proceso)::int AS anio
            FROM facturas
            WHERE empresa_id = :eid
            ORDER BY 1 DESC
        """), {"eid": empresa_id}).fetchall()
        anios_disponibles = [r.anio for r in anios_rows] or [hoy.year]
        if anio not in anios_disponibles:
            anios_disponibles = sorted(set(anios_disponibles + [anio]), reverse=True)

        # Datos por mes
        mes_rows = db.execute(text("""
            SELECT
                EXTRACT(MONTH FROM fecha_proceso)::int AS mes,
                COALESCE(SUM(CASE WHEN tipo_factura='compras' THEN iva ELSE 0 END), 0) AS iva_compras,
                COALESCE(SUM(CASE WHEN tipo_factura='ventas'  THEN iva ELSE 0 END), 0) AS iva_ventas,
                COUNT(CASE WHEN tipo_factura='compras' THEN 1 END) AS n_compras,
                COUNT(CASE WHEN tipo_factura='ventas'  THEN 1 END) AS n_ventas
            FROM facturas
            WHERE empresa_id = :eid
              AND EXTRACT(YEAR FROM fecha_proceso) = :anio
            GROUP BY 1
            ORDER BY 1
        """), {"eid": empresa_id, "anio": anio}).fetchall()

    # Construir lista de 12 meses, rellenando con ceros los que falten
    mes_data = {r.mes: r for r in mes_rows}

    class MesRow:
        def __init__(self, mes, iva_compras=0, iva_ventas=0, n_compras=0, n_ventas=0):
            self.mes = mes
            self.iva_compras = float(iva_compras)
            self.iva_ventas = float(iva_ventas)
            self.n_compras = int(n_compras)
            self.n_ventas = int(n_ventas)

    rows = []
    for m in range(1, 13):
        if m in mes_data:
            r = mes_data[m]
            rows.append(MesRow(m, r.iva_compras, r.iva_ventas, r.n_compras, r.n_ventas))
        else:
            rows.append(MesRow(m))

    class TotalesAnio:
        def __init__(self):
            self.iva_compras = sum(r.iva_compras for r in rows)
            self.iva_ventas  = sum(r.iva_ventas  for r in rows)
            self.n_compras   = sum(r.n_compras   for r in rows)
            self.n_ventas    = sum(r.n_ventas    for r in rows)

    return TEMPLATES.TemplateResponse("reporte_iva.html", {
        "request":           request,
        "usuario":           usuario,
        "anio":              anio,
        "anios_disponibles": anios_disponibles,
        "rows":              rows,
        "totales_anio":      TotalesAnio(),
        "empresa_activa_nombre": empresa_activa_nombre(request),
    })


# ── CAMBIAR EMPRESA ACTIVA ────────────────────────────────────────────────────

@app.post("/empresa/cambiar")
async def cambiar_empresa(request: Request, empresa_id: int = Form(...)):
    """Cambia la empresa activa en la sesión (empresa propia o sub-empresa)."""
    usuario = require_usuario(request)
    if not usuario:
        return RedirectResponse("/login", status_code=302)

    empresa_base_id = usuario["empresa_id"]

    # Verificar que la empresa solicitada es la propia o una sub-empresa del usuario
    with SessionLocal() as db:
        empresa = db.execute(text("""
            SELECT id, nombre FROM empresas
            WHERE id = :eid
              AND (id = :base OR empresa_padre_id = :base)
              AND activa = TRUE
        """), {"eid": empresa_id, "base": empresa_base_id}).fetchone()

    if not empresa:
        return RedirectResponse("/dashboard", status_code=302)

    if empresa.id == empresa_base_id:
        # Volver a empresa propia — limpiar empresa_activa de sesión
        request.session.pop("empresa_activa_id", None)
        request.session.pop("empresa_activa_nombre", None)
    else:
        request.session["empresa_activa_id"]     = empresa.id
        request.session["empresa_activa_nombre"] = empresa.nombre

    return RedirectResponse("/dashboard", status_code=302)


# ── SUB-EMPRESAS ───────────────────────────────────────────────────────────────

@app.get("/mis-empresas", response_class=HTMLResponse)
async def mis_empresas(request: Request):
    usuario = require_usuario(request)
    if not usuario:
        return RedirectResponse("/login", status_code=302)

    empresa_base_id = usuario["empresa_id"]
    with SessionLocal() as db:
        subempresas = db.execute(text("""
            SELECT id, nombre, nit, activa
            FROM empresas
            WHERE empresa_padre_id = :eid
            ORDER BY nombre
        """), {"eid": empresa_base_id}).fetchall()

        empresa_base = db.execute(text(
            "SELECT id, nombre, nit FROM empresas WHERE id = :eid"
        ), {"eid": empresa_base_id}).fetchone()

    return TEMPLATES.TemplateResponse("mis_empresas.html", {
        "request":      request,
        "usuario":      usuario,
        "empresa_base": empresa_base,
        "subempresas":  subempresas,
        "empresa_activa_id": empresa_activa_id(request),
        "empresa_activa_nombre": empresa_activa_nombre(request),
    })


@app.post("/mis-empresas/crear")
async def crear_subempresa(
    request: Request,
    nombre: str = Form(...),
    nit: str = Form(""),
):
    usuario = require_usuario(request)
    if not usuario:
        return RedirectResponse("/login", status_code=302)

    empresa_base_id = usuario["empresa_id"]
    with SessionLocal() as db:
        # Obtener plan_id de la empresa padre para heredarlo
        padre = db.execute(text(
            "SELECT plan_id, email_contacto FROM empresas WHERE id = :eid"
        ), {"eid": empresa_base_id}).fetchone()

        if not padre:
            return RedirectResponse("/mis-empresas", status_code=302)

        db.execute(text("""
            INSERT INTO empresas (nombre, nit, email_contacto, plan_id, empresa_padre_id)
            VALUES (:nombre, :nit, :email, :plan_id, :padre_id)
        """), {
            "nombre":   nombre,
            "nit":      nit or None,
            "email":    f"sub_{empresa_base_id}_{nombre[:20].replace(' ','_').lower()}@internal",
            "plan_id":  padre.plan_id,
            "padre_id": empresa_base_id,
        })
        db.commit()

    return RedirectResponse("/mis-empresas", status_code=302)


@app.post("/mis-empresas/{subempresa_id}/eliminar")
async def eliminar_subempresa(request: Request, subempresa_id: int):
    usuario = require_usuario(request)
    if not usuario:
        return RedirectResponse("/login", status_code=302)

    empresa_base_id = usuario["empresa_id"]
    with SessionLocal() as db:
        # Solo puede eliminar sub-empresas propias que no tengan facturas
        tiene_facturas = db.execute(text(
            "SELECT 1 FROM facturas WHERE empresa_id = :eid LIMIT 1"
        ), {"eid": subempresa_id}).fetchone()

        if not tiene_facturas:
            db.execute(text("""
                DELETE FROM empresas
                WHERE id = :eid AND empresa_padre_id = :padre
            """), {"eid": subempresa_id, "padre": empresa_base_id})
            db.commit()

    # Si estaba operando esa sub-empresa, volver a la principal
    if request.session.get("empresa_activa_id") == subempresa_id:
        request.session.pop("empresa_activa_id", None)
        request.session.pop("empresa_activa_nombre", None)

    return RedirectResponse("/mis-empresas", status_code=302)



# ── PERFIL ────────────────────────────────────────────────────────────────────

@app.get("/perfil", response_class=HTMLResponse)
async def perfil_get(request: Request, msg_ok: str = None, msg_error: str = None):
    usuario = require_usuario(request)
    if not usuario:
        return RedirectResponse("/login", status_code=302)

    eid = empresa_activa_id(request)
    with SessionLocal() as db:
        empresa = db.execute(text("""
            SELECT id, nombre, nit, email_contacto, telefono, direccion
            FROM empresas WHERE id = :eid
        """), {"eid": eid}).fetchone()

        if not empresa:
            return RedirectResponse("/dashboard", status_code=302)

        usuarios_empresa = db.execute(text("""
            SELECT id, nombre, email, activo, ultimo_acceso
            FROM usuarios WHERE empresa_id = :eid ORDER BY id
        """), {"eid": eid}).fetchall()

    return TEMPLATES.TemplateResponse("perfil.html", {
        "request":               request,
        "usuario":               usuario,
        "empresa":               empresa,
        "usuarios_empresa":      usuarios_empresa,
        "empresa_activa_nombre": empresa_activa_nombre(request),
        "msg_ok":                msg_ok,
        "msg_error":             msg_error,
    })


@app.post("/perfil/empresa")
async def perfil_empresa_post(
    request: Request,
    nombre:         str = Form(...),
    nit:            str = Form(""),
    email_contacto: str = Form(""),
    telefono:       str = Form(""),
    direccion:      str = Form(""),
):
    usuario = require_usuario(request)
    if not usuario:
        return RedirectResponse("/login", status_code=302)

    nombre = nombre.strip()
    if not nombre:
        return RedirectResponse("/perfil?msg_error=El+nombre+es+obligatorio", status_code=302)

    eid = empresa_activa_id(request)
    with SessionLocal() as db:
        # Verificar email único (excluyendo la empresa actual)
        if email_contacto:
            dup = db.execute(text("""
                SELECT id FROM empresas
                WHERE email_contacto = :email AND id != :eid
            """), {"email": email_contacto, "eid": eid}).fetchone()
            if dup:
                return RedirectResponse(
                    "/perfil?msg_error=Ese+email+ya+est%C3%A1+en+uso+por+otra+empresa",
                    status_code=302
                )

        db.execute(text("""
            UPDATE empresas
            SET nombre=:nombre, nit=:nit, email_contacto=:email,
                telefono=:telefono, direccion=:direccion
            WHERE id=:eid
        """), {"nombre": nombre, "nit": nit or None, "email": email_contacto or None,
               "telefono": telefono or None, "direccion": direccion or None, "eid": eid})
        db.commit()

    # Actualizar nombre de empresa en sesión
    if request.session.get("empresa_activa_id") == eid:
        request.session["empresa_activa_nombre"] = nombre
    elif usuario["empresa_id"] == eid:
        u = dict(usuario)
        u["empresa_nombre"] = nombre
        request.session["usuario"] = u

    return RedirectResponse("/perfil?msg_ok=Datos+guardados+correctamente", status_code=302)


@app.post("/perfil/password")
async def perfil_password_post(
    request: Request,
    password_actual:    str = Form(...),
    password_nueva:     str = Form(...),
    password_confirmar: str = Form(...),
):
    from services.auth import verify_password, hash_password
    usuario = require_usuario(request)
    if not usuario:
        return RedirectResponse("/login", status_code=302)

    if len(password_nueva) < 6:
        return RedirectResponse("/perfil?msg_error=La+contrase%C3%B1a+debe+tener+al+menos+6+caracteres", status_code=302)

    if password_nueva != password_confirmar:
        return RedirectResponse("/perfil?msg_error=Las+contrase%C3%B1as+no+coinciden", status_code=302)

    with SessionLocal() as db:
        row = db.execute(text("SELECT password_hash FROM usuarios WHERE id=:uid"),
                         {"uid": usuario["id"]}).fetchone()
        if not row or not verify_password(password_actual, row.password_hash):
            return RedirectResponse("/perfil?msg_error=La+contrase%C3%B1a+actual+es+incorrecta", status_code=302)

        db.execute(text("UPDATE usuarios SET password_hash=:ph WHERE id=:uid"),
                   {"ph": hash_password(password_nueva), "uid": usuario["id"]})
        db.commit()

    return RedirectResponse("/perfil?msg_ok=Contrase%C3%B1a+actualizada+correctamente", status_code=302)


@app.post("/perfil/usuario/crear")
async def perfil_crear_usuario(
    request: Request,
    nombre:   str = Form(...),
    email:    str = Form(...),
    password: str = Form(...),
):
    from services.auth import hash_password
    usuario = require_usuario(request)
    if not usuario:
        return RedirectResponse("/login", status_code=302)

    if len(password) < 6:
        return RedirectResponse("/perfil?msg_error=La+contrase%C3%B1a+debe+tener+al+menos+6+caracteres", status_code=302)

    eid = empresa_activa_id(request)
    with SessionLocal() as db:
        existe = db.execute(text("SELECT id FROM usuarios WHERE email=:email"),
                            {"email": email}).fetchone()
        if existe:
            return RedirectResponse("/perfil?msg_error=El+email+ya+est%C3%A1+registrado", status_code=302)

        db.execute(text("""
            INSERT INTO usuarios (empresa_id, nombre, email, password_hash, rol)
            VALUES (:eid, :nombre, :email, :ph, 'usuario')
        """), {"eid": eid, "nombre": nombre, "email": email,
               "ph": hash_password(password)})
        db.commit()

    return RedirectResponse("/perfil?msg_ok=Usuario+creado+correctamente", status_code=302)


# ── ADMIN ─────────────────────────────────────────────────────────────────────

@app.get("/admin", response_class=HTMLResponse)
async def admin_dashboard(request: Request):
    admin = require_admin(request)
    if not admin:
        return RedirectResponse("/login", status_code=302)

    with SessionLocal() as db:
        empresas = db.execute(text("""
            SELECT e.id, e.nombre, e.nit, e.email_contacto, e.activa,
                   COALESCE((
                       SELECT SUM(facturas_total - facturas_usadas)
                       FROM paquetes pk
                       WHERE pk.empresa_id = e.id
                         AND pk.activo = TRUE
                         AND pk.fecha_expira >= CURRENT_DATE
                         AND pk.facturas_usadas < pk.facturas_total
                   ), 0) AS facturas_disponibles
            FROM empresas e
            WHERE e.empresa_padre_id IS NULL
            ORDER BY e.id DESC
        """)).fetchall()

    return TEMPLATES.TemplateResponse("admin/dashboard.html", {
        "request": request,
        "admin":   admin,
        "empresas": empresas,
    })


@app.post("/admin/empresa/crear", response_class=HTMLResponse)
async def admin_crear_empresa(
    request: Request,
    nombre: str = Form(...),
    nit: str = Form(""),
    email_contacto: str = Form(...),
    telefono: str = Form(""),
    notas: str = Form(""),
):
    admin = require_admin(request)
    if not admin:
        return RedirectResponse("/login", status_code=302)

    with SessionLocal() as db:
        # Usar plan 'paygo' por defecto — las empresas compran paquetes según necesiten
        plan_paygo = db.execute(text(
            "SELECT id FROM planes WHERE nombre = 'paygo' LIMIT 1"
        )).fetchone()
        plan_id = plan_paygo.id if plan_paygo else 4  # fallback al id 4 (paygo por schema)

        db.execute(text("""
            INSERT INTO empresas (nombre, nit, email_contacto, telefono, plan_id, notas)
            VALUES (:nombre, :nit, :email, :telefono, :plan_id, :notas)
        """), {"nombre": nombre, "nit": nit, "email": email_contacto,
               "telefono": telefono, "plan_id": plan_id, "notas": notas})
        db.commit()

    return RedirectResponse("/admin", status_code=302)


@app.get("/admin/empresa/{empresa_id}", response_class=HTMLResponse)
async def admin_ver_empresa(request: Request, empresa_id: int):
    admin = require_admin(request)
    if not admin:
        return RedirectResponse("/login", status_code=302)

    hoy = date.today()
    with SessionLocal() as db:
        empresa = db.execute(text("""
            SELECT e.*, p.nombre AS plan_nombre, p.facturas_incluidas
            FROM empresas e JOIN planes p ON p.id = e.plan_id
            WHERE e.id = :eid
        """), {"eid": empresa_id}).fetchone()

        if not empresa:
            return RedirectResponse("/admin", status_code=302)

        usuarios = db.execute(text("""
            SELECT id, nombre, email, rol, activo, ultimo_acceso
            FROM usuarios WHERE empresa_id = :eid ORDER BY id
        """), {"eid": empresa_id}).fetchall()

        paquetes_raw = db.execute(text("""
            SELECT id, nombre, facturas_total, facturas_usadas, precio_bs,
                   fecha_compra, fecha_expira, activo,
                   (facturas_total - facturas_usadas) AS restantes,
                   (fecha_expira - CURRENT_DATE)      AS dias_restantes,
                   (fecha_expira >= CURRENT_DATE AND activo AND facturas_usadas < facturas_total) AS vigente
            FROM paquetes WHERE empresa_id = :eid
            ORDER BY fecha_compra ASC, id ASC
        """), {"eid": empresa_id}).fetchall()

    # Asignar orden_consumo a vigentes (FIFO: el más antiguo es #1)
    orden = 1
    paquetes = []
    for p in paquetes_raw:
        row = dict(p._mapping)
        row["orden_consumo"] = orden if p.vigente else None
        if p.vigente:
            orden += 1
        paquetes.append(row)
    # Reordenar: más recientes primero para mostrar en UI
    paquetes = list(reversed(paquetes))

    cuota = quota.resumen_cuota(empresa_id)

    return TEMPLATES.TemplateResponse("admin/empresa.html", {
        "request": request, "admin": admin,
        "empresa": empresa, "usuarios": usuarios,
        "hoy": hoy, "paquetes": paquetes, "cuota": cuota,
    })


@app.post("/admin/empresa/{empresa_id}/usuario/crear", response_class=HTMLResponse)
async def admin_crear_usuario(
    request: Request,
    empresa_id: int,
    nombre: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
):
    from services.auth import hash_password
    admin = require_admin(request)
    if not admin:
        return RedirectResponse("/login", status_code=302)

    with SessionLocal() as db:
        db.execute(text("""
            INSERT INTO usuarios (empresa_id, nombre, email, password_hash, rol)
            VALUES (:eid, :nombre, :email, :ph, 'usuario')
        """), {"eid": empresa_id, "nombre": nombre, "email": email,
               "ph": hash_password(password)})
        db.commit()

    return RedirectResponse(f"/admin/empresa/{empresa_id}", status_code=302)


@app.post("/admin/empresa/{empresa_id}/activar")
async def admin_activar(request: Request, empresa_id: int, activa: str = Form(...)):
    admin = require_admin(request)
    if not admin:
        return RedirectResponse("/login", status_code=302)
    # El form envia "true" o "false" como string
    activa_bool = activa.lower() == "true"
    with SessionLocal() as db:
        db.execute(text("UPDATE empresas SET activa=:a WHERE id=:eid"), {"a": activa_bool, "eid": empresa_id})
        db.commit()
    return RedirectResponse(f"/admin/empresa/{empresa_id}", status_code=302)


@app.post("/admin/empresa/{empresa_id}/plan")
async def admin_cambiar_plan(request: Request, empresa_id: int, plan_id: int = Form(...)):
    admin = require_admin(request)
    if not admin:
        return RedirectResponse("/login", status_code=302)
    with SessionLocal() as db:
        db.execute(text("UPDATE empresas SET plan_id=:pid WHERE id=:eid"), {"pid": plan_id, "eid": empresa_id})
        db.commit()
    return RedirectResponse(f"/admin/empresa/{empresa_id}", status_code=302)


@app.post("/admin/empresa/{empresa_id}/paquete/agregar")
async def admin_agregar_paquete(
    request: Request,
    empresa_id: int,
    nombre: str = Form(...),
    facturas: int = Form(...),
    precio_bs: float = Form(0.0),
    notas: str = Form(""),
):
    admin = require_admin(request)
    if not admin:
        return RedirectResponse("/login", status_code=302)
    quota.agregar_paquete(
        empresa_id=empresa_id,
        nombre=nombre,
        facturas=facturas,
        precio_bs=precio_bs,
        notas=notas or None,
    )
    return RedirectResponse(f"/admin/empresa/{empresa_id}", status_code=302)


@app.post("/admin/empresa/{empresa_id}/paquete/{paquete_id}/cancelar")
async def admin_cancelar_paquete(request: Request, empresa_id: int, paquete_id: int):
    admin = require_admin(request)
    if not admin:
        return RedirectResponse("/login", status_code=302)
    with SessionLocal() as db:
        db.execute(text("UPDATE paquetes SET activo=FALSE WHERE id=:pid AND empresa_id=:eid"),
                   {"pid": paquete_id, "eid": empresa_id})
        db.commit()
    return RedirectResponse(f"/admin/empresa/{empresa_id}", status_code=302)



# ── ADMIN USUARIOS — editar perfil y reset contraseña ──────────────────────────

@app.post("/admin/usuario/{usuario_id}/editar")
async def admin_editar_usuario(
    request: Request,
    usuario_id: int,
    nombre: str = Form(...),
    email: str = Form(...),
    activo: str = Form(None),
):
    admin = require_admin(request)
    if not admin:
        return RedirectResponse("/login", status_code=302)

    activo_bool = activo == "true"

    with SessionLocal() as db:
        row = db.execute(text("SELECT empresa_id FROM usuarios WHERE id = :uid"),
                         {"uid": usuario_id}).fetchone()
        if not row:
            return RedirectResponse("/admin", status_code=302)
        empresa_id = row.empresa_id

        db.execute(text("""
            UPDATE usuarios SET nombre=:nombre, email=:email, activo=:activo
            WHERE id=:uid
        """), {"nombre": nombre, "email": email,
               "activo": activo_bool, "uid": usuario_id})
        db.commit()

    return RedirectResponse(f"/admin/empresa/{empresa_id}", status_code=302)


@app.post("/admin/usuario/{usuario_id}/reset-password")
async def admin_reset_password(
    request: Request,
    usuario_id: int,
    password: str = Form(...),
):
    from services.auth import hash_password
    admin = require_admin(request)
    if not admin:
        return RedirectResponse("/login", status_code=302)

    if len(password) < 6:
        return RedirectResponse("/admin", status_code=302)

    with SessionLocal() as db:
        row = db.execute(text("SELECT empresa_id FROM usuarios WHERE id = :uid"),
                         {"uid": usuario_id}).fetchone()
        if not row:
            return RedirectResponse("/admin", status_code=302)
        empresa_id = row.empresa_id

        db.execute(text("""
            UPDATE usuarios SET password_hash=:ph WHERE id=:uid
        """), {"ph": hash_password(password), "uid": usuario_id})
        db.commit()

    return RedirectResponse(f"/admin/empresa/{empresa_id}", status_code=302)


# ── ADMIN INGRESOS ─────────────────────────────────────────────────────────────

@app.get("/admin/ingresos", response_class=HTMLResponse)
async def admin_ingresos(request: Request, anio: int = None):
    admin = require_admin(request)
    if not admin:
        return RedirectResponse("/login", status_code=302)

    hoy = date.today()
    anio = anio or hoy.year

    with SessionLocal() as db:
        # Resumen por mes del año seleccionado
        por_mes = db.execute(text("""
            SELECT
                EXTRACT(MONTH FROM fecha_compra)::int AS mes,
                COUNT(*)                               AS num_paquetes,
                SUM(facturas_total)                    AS facturas_vendidas,
                SUM(precio_bs)                         AS ingresos_bs
            FROM paquetes
            WHERE EXTRACT(YEAR FROM fecha_compra) = :anio
            GROUP BY 1
            ORDER BY 1
        """), {"anio": anio}).fetchall()

        # Resumen por empresa (todo el año)
        por_empresa = db.execute(text("""
            SELECT
                e.nombre                               AS empresa,
                COUNT(pk.id)                           AS num_paquetes,
                SUM(pk.facturas_total)                 AS facturas_vendidas,
                SUM(pk.precio_bs)                      AS ingresos_bs,
                MAX(pk.fecha_compra)                   AS ultimo_paquete
            FROM paquetes pk
            JOIN empresas e ON e.id = pk.empresa_id
            WHERE EXTRACT(YEAR FROM pk.fecha_compra) = :anio
            GROUP BY e.id, e.nombre
            ORDER BY ingresos_bs DESC
        """), {"anio": anio}).fetchall()

        # Detalle de todos los paquetes del año
        detalle = db.execute(text("""
            SELECT
                pk.fecha_compra,
                e.nombre   AS empresa,
                pk.nombre  AS paquete,
                pk.facturas_total,
                pk.facturas_usadas,
                pk.precio_bs,
                pk.fecha_expira,
                pk.activo,
                (pk.fecha_expira >= CURRENT_DATE AND pk.activo
                 AND pk.facturas_usadas < pk.facturas_total) AS vigente
            FROM paquetes pk
            JOIN empresas e ON e.id = pk.empresa_id
            WHERE EXTRACT(YEAR FROM pk.fecha_compra) = :anio
            ORDER BY pk.fecha_compra DESC, pk.id DESC
        """), {"anio": anio}).fetchall()

        # Total del año
        total_anio = db.execute(text("""
            SELECT
                COUNT(*)              AS num_paquetes,
                COALESCE(SUM(facturas_total), 0) AS facturas_vendidas,
                COALESCE(SUM(precio_bs), 0)      AS ingresos_bs
            FROM paquetes
            WHERE EXTRACT(YEAR FROM fecha_compra) = :anio
        """), {"anio": anio}).fetchone()

        # Años disponibles para el selector
        anios = db.execute(text("""
            SELECT DISTINCT EXTRACT(YEAR FROM fecha_compra)::int AS anio
            FROM paquetes ORDER BY 1 DESC
        """)).fetchall()

    # Datos del gráfico: ingresos por mes (12 posiciones)
    meses_data = {r.mes: float(r.ingresos_bs or 0) for r in por_mes}
    grafico_ingresos = [round(meses_data.get(m, 0), 2) for m in range(1, 13)]

    return TEMPLATES.TemplateResponse("admin/ingresos.html", {
        "request":          request,
        "admin":            admin,
        "anio":             anio,
        "anios":            [r.anio for r in anios] or [hoy.year],
        "por_mes":          por_mes,
        "por_empresa":      por_empresa,
        "detalle":          detalle,
        "total_anio":       total_anio,
        "grafico_ingresos": grafico_ingresos,
        "hoy":              hoy,
    })

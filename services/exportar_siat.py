"""
Exportacion de libros de compras y ventas en formato SIAT/SIN Bolivia.
Genera un archivo Excel con dos hojas: Compras y Ventas.

Uso:
    python services/exportar_siat.py <empresa_id> [--mes 3 --anio 2026] [--salida reporte.xlsx]
"""
import sys
import os
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import text
from models.base import SessionLocal

try:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
except ImportError:
    print("ERROR: Instala openpyxl con: pip install openpyxl")
    sys.exit(1)


# Colores SIAT
COLOR_ENCABEZADO_COMPRAS = "1F4E79"   # azul oscuro
COLOR_ENCABEZADO_VENTAS  = "375623"   # verde oscuro
COLOR_FILA_PAR           = "D9E1F2"
COLOR_DUPLICADO          = "FFD966"   # amarillo para duplicados
COLOR_BAJA_CONFIANZA     = "FCE4D6"   # naranja suave para baja confianza IA
FUENTE_BLANCA            = Font(bold=True, color="FFFFFF", size=10)
FUENTE_NORMAL            = Font(size=10)
FUENTE_TITULO            = Font(bold=True, size=11)


def _borde_fino():
    lado = Side(style="thin", color="AAAAAA")
    return Border(left=lado, right=lado, top=lado, bottom=lado)


def _encabezado_celda(ws, fila, col, valor, color_hex):
    cell = ws.cell(row=fila, column=col, value=valor)
    cell.font      = FUENTE_BLANCA
    cell.fill      = PatternFill("solid", fgColor=color_hex)
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    cell.border    = _borde_fino()
    return cell


def _dato_celda(ws, fila, col, valor, es_par=False, formato=None, alineacion="left",
                es_duplicado=False, baja_confianza=False):
    cell = ws.cell(row=fila, column=col, value=valor)
    cell.font      = FUENTE_NORMAL
    cell.alignment = Alignment(horizontal=alineacion, vertical="center")
    cell.border    = _borde_fino()
    if es_duplicado:
        cell.fill = PatternFill("solid", fgColor=COLOR_DUPLICADO)
    elif baja_confianza:
        cell.fill = PatternFill("solid", fgColor=COLOR_BAJA_CONFIANZA)
    elif es_par:
        cell.fill = PatternFill("solid", fgColor=COLOR_FILA_PAR)
    if formato:
        cell.number_format = formato
    return cell


def _autoajustar_columnas(ws, anchos: list):
    for i, ancho in enumerate(anchos, start=1):
        ws.column_dimensions[get_column_letter(i)].width = ancho


def _agregar_titulo(ws, empresa_nombre: str, tipo: str, mes: int, anio: int):
    from calendar import month_name
    meses_es = ["", "Enero","Febrero","Marzo","Abril","Mayo","Junio",
                "Julio","Agosto","Septiembre","Octubre","Noviembre","Diciembre"]
    ws.merge_cells("A1:N1")
    titulo = ws["A1"]
    titulo.value     = f"LIBRO DE {tipo.upper()} — {empresa_nombre.upper()}"
    titulo.font      = Font(bold=True, size=13)
    titulo.alignment = Alignment(horizontal="center", vertical="center")

    ws.merge_cells("A2:N2")
    subtitulo = ws["A2"]
    subtitulo.value     = f"Periodo: {meses_es[mes]} {anio}"
    subtitulo.font      = Font(italic=True, size=10)
    subtitulo.alignment = Alignment(horizontal="center")
    ws.row_dimensions[1].height = 22
    ws.row_dimensions[2].height = 16


def generar_libro(empresa_id: int, anio: int, mes: int, archivo_salida: str,
                  filtro_tipo: str = None) -> tuple:
    """
    Genera el Excel SIAT con hojas de Compras y/o Ventas.
    filtro_tipo: None = ambas hojas, 'compras' = solo compras, 'ventas' = solo ventas.
    Retorna la ruta del archivo generado.
    """
    with SessionLocal() as db:
        # Datos de la empresa
        empresa = db.execute(text("""
            SELECT e.nombre, e.nit FROM empresas e WHERE e.id = :eid
        """), {"eid": empresa_id}).fetchone()

        if not empresa:
            raise ValueError(f"Empresa {empresa_id} no encontrada")

        empresa_nombre = empresa.nombre

        # Facturas del periodo
        rows = db.execute(text("""
            SELECT
                f.id,
                f.numero_factura,
                f.fecha_factura,
                f.nit_proveedor,
                f.proveedor,
                f.nit_cliente,
                f.cliente,
                f.codigo_autorizacion,
                COALESCE(f.subtotal, 0)       AS subtotal,
                COALESCE(f.descuentos, 0)     AS descuentos,
                COALESCE(f.base_imponible, 0) AS base_imponible,
                COALESCE(f.iva, 0)            AS iva,
                COALESCE(f.total, 0)          AS total,
                f.tipo_factura,
                f.es_excedente,
                f.es_duplicado,
                COALESCE(f.confianza, 100) AS confianza
            FROM facturas f
            WHERE f.empresa_id = :empresa_id
              AND EXTRACT(YEAR  FROM f.fecha_proceso) = :anio
              AND EXTRACT(MONTH FROM f.fecha_proceso) = :mes
            ORDER BY f.tipo_factura, f.fecha_factura, f.numero_factura
        """), {"empresa_id": empresa_id, "anio": anio, "mes": mes}).fetchall()

    if filtro_tipo == "compras":
        compras = [r for r in rows if r.tipo_factura == "compras"]
        ventas  = []
    elif filtro_tipo == "ventas":
        compras = []
        ventas  = [r for r in rows if r.tipo_factura == "ventas"]
    else:
        compras = [r for r in rows if r.tipo_factura == "compras"]
        ventas  = [r for r in rows if r.tipo_factura == "ventas"]

    wb = openpyxl.Workbook()
    wb.remove(wb.active)  # eliminar hoja default

    dup_c = 0
    dup_v = 0

    # ── Hoja Compras ──────────────────────────────────────────────────────
    if filtro_tipo != "ventas":
        ws_c = wb.create_sheet("Compras")
        _agregar_titulo(ws_c, empresa_nombre, "Compras", mes, anio)

        cols_compras = [
            "N°", "N° Factura", "Fecha", "NIT Proveedor", "Razon Social Proveedor",
            "Cod. Autorizacion", "Subtotal (Bs.)", "Descuentos (Bs.)",
            "Base Imponible (Bs.)", "IVA 13% (Bs.)", "Total (Bs.)", "Credito Fiscal (Bs.)"
        ]
        anchos_c = [5, 12, 12, 16, 35, 22, 15, 15, 18, 14, 14, 16]
        FILA_ENC_C = 4
        ws_c.row_dimensions[FILA_ENC_C].height = 30

        for col, titulo in enumerate(cols_compras, start=1):
            _encabezado_celda(ws_c, FILA_ENC_C, col, titulo, COLOR_ENCABEZADO_COMPRAS)

        total_c = {"subtotal": 0, "descuentos": 0, "base": 0, "iva": 0, "total": 0, "credito": 0}
        bconf_c = 0
        for i, r in enumerate(compras, start=1):
            fila   = FILA_ENC_C + i
            es_par = i % 2 == 0
            dup    = bool(r.es_duplicado)
            bconf  = not dup and int(r.confianza or 100) < 50
            if dup:
                dup_c += 1
            if bconf:
                bconf_c += 1
            credito_fiscal = float(r.iva)

            _dato_celda(ws_c, fila, 1,  i,                          es_par, alineacion="center", es_duplicado=dup, baja_confianza=bconf)
            _dato_celda(ws_c, fila, 2,  r.numero_factura,           es_par, es_duplicado=dup, baja_confianza=bconf)
            _dato_celda(ws_c, fila, 3,  r.fecha_factura,            es_par, "DD/MM/YYYY",  es_duplicado=dup, baja_confianza=bconf)
            _dato_celda(ws_c, fila, 4,  r.nit_proveedor,            es_par, es_duplicado=dup, baja_confianza=bconf)
            _dato_celda(ws_c, fila, 5,  r.proveedor,                es_par, es_duplicado=dup, baja_confianza=bconf)
            _dato_celda(ws_c, fila, 6,  r.codigo_autorizacion,      es_par, es_duplicado=dup, baja_confianza=bconf)
            _dato_celda(ws_c, fila, 7,  float(r.subtotal),          es_par, "#,##0.00", "right", dup, bconf)
            _dato_celda(ws_c, fila, 8,  float(r.descuentos),        es_par, "#,##0.00", "right", dup, bconf)
            _dato_celda(ws_c, fila, 9,  float(r.base_imponible),    es_par, "#,##0.00", "right", dup, bconf)
            _dato_celda(ws_c, fila, 10, float(r.iva),               es_par, "#,##0.00", "right", dup, bconf)
            _dato_celda(ws_c, fila, 11, float(r.total),             es_par, "#,##0.00", "right", dup, bconf)
            _dato_celda(ws_c, fila, 12, credito_fiscal,             es_par, "#,##0.00", "right", dup, bconf)

            total_c["subtotal"]   += float(r.subtotal)
            total_c["descuentos"] += float(r.descuentos)
            total_c["base"]       += float(r.base_imponible)
            total_c["iva"]        += float(r.iva)
            total_c["total"]      += float(r.total)
            total_c["credito"]    += credito_fiscal

        # Fila de totales
        fila_tot = FILA_ENC_C + len(compras) + 1
        ws_c.cell(row=fila_tot, column=1, value="TOTAL").font = Font(bold=True, size=10)
        for col, val in [(7, total_c["subtotal"]), (8, total_c["descuentos"]),
                         (9, total_c["base"]),     (10, total_c["iva"]),
                         (11, total_c["total"]),   (12, total_c["credito"])]:
            cell = ws_c.cell(row=fila_tot, column=col, value=val)
            cell.font          = Font(bold=True, size=10)
            cell.number_format = "#,##0.00"
            cell.alignment     = Alignment(horizontal="right")
            cell.border        = _borde_fino()

        # Notas al pie de compras
        fila_nota = fila_tot + 2
        if dup_c > 0:
            nota = ws_c.cell(row=fila_nota, column=1,
                             value=f"⚠ {dup_c} factura(s) en amarillo: posibles duplicados (mismo NIT + N° factura).")
            nota.font      = Font(italic=True, size=9, color="C55A11")
            nota.fill      = PatternFill("solid", fgColor="FFF2CC")
            ws_c.merge_cells(start_row=fila_nota, start_column=1,
                             end_row=fila_nota, end_column=len(cols_compras))
            fila_nota += 1
        if bconf_c > 0:
            nota2 = ws_c.cell(row=fila_nota, column=1,
                              value=f"⚠ {bconf_c} factura(s) en naranja: baja confianza IA (campos incompletos). Verifica manualmente.")
            nota2.font      = Font(italic=True, size=9, color="833C00")
            nota2.fill      = PatternFill("solid", fgColor="FCE4D6")
            ws_c.merge_cells(start_row=fila_nota, start_column=1,
                             end_row=fila_nota, end_column=len(cols_compras))

        _autoajustar_columnas(ws_c, anchos_c)

    # ── Hoja Ventas ───────────────────────────────────────────────────────
    if filtro_tipo != "compras":
        ws_v = wb.create_sheet("Ventas")
        _agregar_titulo(ws_v, empresa_nombre, "Ventas", mes, anio)

        cols_ventas = [
            "N°", "N° Factura", "Fecha", "NIT Cliente", "Nombre Cliente",
            "Cod. Autorizacion", "Subtotal (Bs.)", "Descuentos (Bs.)",
            "Base Imponible (Bs.)", "IVA 13% (Bs.)", "Total (Bs.)", "Debito Fiscal (Bs.)"
        ]
        anchos_v = [5, 12, 12, 16, 35, 22, 15, 15, 18, 14, 14, 16]
        FILA_ENC_V = 4
        ws_v.row_dimensions[FILA_ENC_V].height = 30

        for col, titulo in enumerate(cols_ventas, start=1):
            _encabezado_celda(ws_v, FILA_ENC_V, col, titulo, COLOR_ENCABEZADO_VENTAS)

        total_v = {"subtotal": 0, "descuentos": 0, "base": 0, "iva": 0, "total": 0, "debito": 0}
        bconf_v = 0
        for i, r in enumerate(ventas, start=1):
            fila   = FILA_ENC_V + i
            es_par = i % 2 == 0
            dup    = bool(r.es_duplicado)
            bconf  = not dup and int(r.confianza or 100) < 50
            if dup:
                dup_v += 1
            if bconf:
                bconf_v += 1
            debito_fiscal = float(r.iva)

            _dato_celda(ws_v, fila, 1,  i,                       es_par, alineacion="center", es_duplicado=dup, baja_confianza=bconf)
            _dato_celda(ws_v, fila, 2,  r.numero_factura,        es_par, es_duplicado=dup, baja_confianza=bconf)
            _dato_celda(ws_v, fila, 3,  r.fecha_factura,         es_par, "DD/MM/YYYY",  es_duplicado=dup, baja_confianza=bconf)
            _dato_celda(ws_v, fila, 4,  r.nit_cliente,           es_par, es_duplicado=dup, baja_confianza=bconf)
            _dato_celda(ws_v, fila, 5,  r.cliente,               es_par, es_duplicado=dup, baja_confianza=bconf)
            _dato_celda(ws_v, fila, 6,  r.codigo_autorizacion,   es_par, es_duplicado=dup, baja_confianza=bconf)
            _dato_celda(ws_v, fila, 7,  float(r.subtotal),       es_par, "#,##0.00", "right", dup, bconf)
            _dato_celda(ws_v, fila, 8,  float(r.descuentos),     es_par, "#,##0.00", "right", dup, bconf)
            _dato_celda(ws_v, fila, 9,  float(r.base_imponible), es_par, "#,##0.00", "right", dup, bconf)
            _dato_celda(ws_v, fila, 10, float(r.iva),            es_par, "#,##0.00", "right", dup, bconf)
            _dato_celda(ws_v, fila, 11, float(r.total),          es_par, "#,##0.00", "right", dup, bconf)
            _dato_celda(ws_v, fila, 12, debito_fiscal,           es_par, "#,##0.00", "right", dup, bconf)

            total_v["subtotal"]   += float(r.subtotal)
            total_v["descuentos"] += float(r.descuentos)
            total_v["base"]       += float(r.base_imponible)
            total_v["iva"]        += float(r.iva)
            total_v["total"]      += float(r.total)
            total_v["debito"]     += debito_fiscal

        fila_tot_v = FILA_ENC_V + len(ventas) + 1
        ws_v.cell(row=fila_tot_v, column=1, value="TOTAL").font = Font(bold=True, size=10)
        for col, val in [(7, total_v["subtotal"]),   (8, total_v["descuentos"]),
                         (9, total_v["base"]),        (10, total_v["iva"]),
                         (11, total_v["total"]),      (12, total_v["debito"])]:
            cell = ws_v.cell(row=fila_tot_v, column=col, value=val)
            cell.font          = Font(bold=True, size=10)
            cell.number_format = "#,##0.00"
            cell.alignment     = Alignment(horizontal="right")
            cell.border        = _borde_fino()

        fila_nota_v = fila_tot_v + 2
        if dup_v > 0:
            nota = ws_v.cell(row=fila_nota_v, column=1,
                             value=f"⚠ {dup_v} factura(s) en amarillo: posibles duplicados (mismo NIT + N° factura).")
            nota.font      = Font(italic=True, size=9, color="C55A11")
            nota.fill      = PatternFill("solid", fgColor="FFF2CC")
            ws_v.merge_cells(start_row=fila_nota_v, start_column=1,
                             end_row=fila_nota_v, end_column=len(cols_ventas))
            fila_nota_v += 1
        if bconf_v > 0:
            nota2 = ws_v.cell(row=fila_nota_v, column=1,
                              value=f"⚠ {bconf_v} factura(s) en naranja: baja confianza IA (campos incompletos). Verifica manualmente.")
            nota2.font      = Font(italic=True, size=9, color="833C00")
            nota2.fill      = PatternFill("solid", fgColor="FCE4D6")
            ws_v.merge_cells(start_row=fila_nota_v, start_column=1,
                             end_row=fila_nota_v, end_column=len(cols_ventas))

        _autoajustar_columnas(ws_v, anchos_v)

    # ── Guardar ───────────────────────────────────────────────────────────
    wb.save(archivo_salida)
    return archivo_salida, dup_c + dup_v


# ─────────────────────────────────────────────
# Punto de entrada CLI
# ─────────────────────────────────────────────

if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        print("Uso: python services/exportar_siat.py <empresa_id> [--mes N] [--anio N] [--salida archivo.xlsx]")
        sys.exit(1)

    empresa_id = int(args[0])
    hoy        = date.today()
    anio       = hoy.year
    mes        = hoy.month
    salida     = None

    def _get_arg(args, flag, cast=str):
        idx = args.index(flag)
        if idx + 1 >= len(args):
            print(f"Error: {flag} requiere un valor")
            sys.exit(1)
        return cast(args[idx + 1])

    if "--anio" in args:
        anio = _get_arg(args, "--anio", int)
    if "--mes" in args:
        mes  = _get_arg(args, "--mes", int)
    if "--salida" in args:
        salida = _get_arg(args, "--salida")

    if not salida:
        salida = f"libro_SIAT_{empresa_id}_{anio}_{mes:02d}.xlsx"

    print(f"Generando libro SIAT — empresa {empresa_id} — {mes:02d}/{anio}...")
    ruta, dups = generar_libro(empresa_id, anio, mes, salida)
    print(f"Exportado: {ruta}")
    if dups:
        print(f"AVISO: {dups} factura(s) marcadas como posibles duplicados en el Excel.")

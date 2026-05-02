"""
Parser de facturas electroncias bolivianas en formato XML del SIN (SIAT).
No consume tokens de Groq — parsea directamente la estructura XML.
"""
import xml.etree.ElementTree as ET
from datetime import datetime


def _txt(cabecera, tag):
    el = cabecera.find(tag)
    if el is None:
        return None
    # xsi:nil="true" aparece como texto vacio o None
    val = (el.text or "").strip()
    return val if val else None


def _num(cabecera, tag):
    val = _txt(cabecera, tag)
    if val is None:
        return None
    try:
        return float(val)
    except ValueError:
        return None


def extract_xml(file_path: str) -> dict:
    """
    Parsea un XML de factura electronica boliviana (SIN/SIAT).
    Devuelve el mismo dict que extractor.extract() para ser compatible con insert_factura().
    """
    try:
        tree = ET.parse(file_path)
    except ET.ParseError as e:
        raise ValueError(f"XML invalido: {e}")

    root = tree.getroot()

    # El XML puede tener distintos nombres de raiz segun el tipo de factura
    # pero la cabecera siempre es <cabecera>
    cab = root.find("cabecera")
    if cab is None:
        raise ValueError("XML no tiene elemento <cabecera> — no es una factura SIN valida")

    # ── Fecha ────────────────────────────────────────────────────────────────
    fecha_raw = _txt(cab, "fechaEmision")
    fecha_factura = None
    if fecha_raw:
        # Formato: 2026-03-11T11:33:38.986 → solo la parte de fecha
        try:
            fecha_factura = datetime.fromisoformat(fecha_raw).date().isoformat()
        except ValueError:
            fecha_factura = fecha_raw[:10] if len(fecha_raw) >= 10 else fecha_raw

    # ── Montos ───────────────────────────────────────────────────────────────
    total             = _num(cab, "montoTotal") or 0.0
    descuento         = _num(cab, "descuentoAdicional") or 0.0
    monto_sujeto_iva  = _num(cab, "montoTotalSujetoIva") or total

    # IVA boliviano = 13% incluido en el precio (no encima)
    # Formula: IVA = total_sujeto_iva * 13 / 113
    iva           = round(monto_sujeto_iva * 13 / 113, 2)
    base_imponible = round(monto_sujeto_iva - iva, 2)
    subtotal      = round(total + descuento, 2)

    # ── Items (puede haber multiples <detalle>) ───────────────────────────────
    items = []
    for i, det in enumerate(root.findall("detalle"), start=1):
        descripcion     = (_txt(det, "descripcion") or "").strip()
        cantidad_raw    = _txt(det, "cantidad")
        precio_raw      = _txt(det, "precioUnitario")
        subtotal_item   = _num(det, "subTotal")
        descuento_item  = _num(det, "montoDescuento") or 0.0

        try:
            cantidad = float(cantidad_raw) if cantidad_raw else None
        except ValueError:
            cantidad = None

        try:
            precio_unitario = float(precio_raw) if precio_raw else None
        except ValueError:
            precio_unitario = None

        items.append({
            "linea":           i,
            "descripcion":     descripcion or None,
            "cantidad":        cantidad,
            "precio_unitario": precio_unitario,
            "importe":         subtotal_item,
        })

    # ── Resultado compatible con insert_factura() ─────────────────────────────
    data = {
        "nit_proveedor":       _txt(cab, "nitEmisor"),
        "proveedor":           _txt(cab, "razonSocialEmisor"),
        "nit_cliente":         _txt(cab, "numeroDocumento"),
        "cliente":             _txt(cab, "nombreRazonSocial"),
        "numero_factura":      _txt(cab, "numeroFactura"),
        "fecha_factura":       fecha_factura,
        "codigo_autorizacion": _txt(cab, "cuf"),
        "subtotal":            subtotal,
        "descuentos":          descuento,
        "base_imponible":      base_imponible,
        "iva":                 iva,
        "total":               total,
        "items":               items,
    }

    # Guardar copia del XML parseado como raw
    data["raw_ia_json"] = {k: v for k, v in data.items() if k != "items"}

    # Calcular confianza reutilizando la funcion del extractor de imagenes
    from extractor import calcular_confianza
    data["confianza"] = calcular_confianza(data, iva_inconsistente=False)

    return data

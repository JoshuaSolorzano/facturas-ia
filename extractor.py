import os
import re
import json
import base64
from io import BytesIO
from dotenv import load_dotenv
import requests

load_dotenv()

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
MODEL = "meta-llama/llama-4-scout-17b-16e-instruct"

PROMPT_PRINCIPAL = """
Eres un experto en facturas del sistema tributario boliviano (SIN - Servicio de Impuestos Nacionales).

Analiza la imagen de esta factura boliviana y extrae los datos en JSON con exactamente estos campos:

{
  "nit_proveedor": "NIT del emisor (empresa que emite la factura). Solo dígitos, sin guiones ni puntos.",
  "proveedor": "Razón social del emisor exactamente como aparece en la factura",
  "nit_cliente": "NIT o CI del comprador/cliente. Solo dígitos.",
  "cliente": "Nombre completo del cliente/comprador como aparece en la factura",
  "numero_factura": "Número de factura (campo N° FACTURA). Solo el número, sin ceros a la izquierda innecesarios.",
  "fecha_factura": "Fecha en formato YYYY-MM-DD",
  "codigo_autorizacion": "CUF completo — cadena alfanumérica larga (40+ caracteres) que aparece tras 'CUF:' o 'CÓDIGO DE AUTORIZACIÓN:'. Cópiala COMPLETA sin espacios.",
  "subtotal": 0.00,
  "descuentos": 0.00,
  "base_imponible": 0.00,
  "iva": 0.00,
  "total": 0.00,
  "items": [
    {
      "linea": 1,
      "descripcion": "Descripción del producto o servicio",
      "cantidad": 1,
      "precio_unitario": 0.00,
      "importe": 0.00
    }
  ]
}

GUÍA ESPECÍFICA PARA FACTURAS BOLIVIANAS:

1. ESTRUCTURA DE LA FACTURA:
   - Arriba: nombre/logo del emisor, NIT del emisor, número de factura, fecha
   - Medio: datos del cliente (NIT/CI y nombre), detalle de productos/servicios
   - Abajo: subtotal, descuentos, base imponible, IVA (13%), total, CUF/código de autorización

2. CAMPOS CRÍTICOS:
   - NIT: siempre numérico (ej: 1234567890, 4728394). El NIT del emisor suele estar en el encabezado junto al nombre de la empresa
   - N° FACTURA: número correlativo (ej: 46, 1523, 000017949). Puede aparecer como "N° FACTURA", "FACTURA N°" o "NÚMERO"
   - FECHA: puede estar como "DD/MM/YYYY", "DD-MM-YYYY" o en palabras. Convertir siempre a YYYY-MM-DD
   - CUF: cadena como "3F2A1B..." de 40+ caracteres. Aparece al final de la factura. NO confundir con el número de factura
   - IVA: en Bolivia es exactamente el 13% de la base imponible. Si ves "DF" o "Débito Fiscal" es el IVA
   - BASE IMPONIBLE: también puede llamarse "Importe Base" o el monto antes del IVA. total / 1.13 = base_imponible
   - TOTAL: importe final pagado. Puede aparecer como "TOTAL Bs.", "IMPORTE TOTAL" o "TOTAL A PAGAR"

3. TIPOS DE FACTURA BOLIVIANA:
   - Factura manual/computarizada: formato clásico con todos los campos
   - Factura electrónica (en línea): tiene QR y CUF prominente
   - Nota fiscal: similar pero puede tener campos distintos
   - Si ves "RECIBO" en vez de "FACTURA", igual extrae todos los campos que puedas

4. CASOS ESPECIALES:
   - Si el cliente es "S/N" o "S/D" o similar, usar null para nit_cliente y cliente
   - Si no hay items detallados (factura de servicio global), crear un item con la descripción general
   - El número de factura NUNCA es el mismo que el CUF
   - Si hay varios NITs visibles, el del EMISOR es el que aparece junto al nombre de la empresa arriba

5. VALIDACIÓN MATEMÁTICA:
   - base_imponible * 1.13 debe ser igual al total (con ±0.02 de diferencia por redondeo)
   - iva = base_imponible * 0.13
   - Si el total no cuadra con este cálculo, reporta los valores tal como aparecen en la factura

RESPONDE SOLO CON EL JSON. Sin explicaciones, sin markdown, sin texto adicional.
"""

PROMPT_SEGUNDA_PASADA = """
La extracción anterior de esta factura boliviana tuvo baja confianza. Algunos campos críticos están vacíos o incorrectos.

Datos que se extrajeron en el intento anterior:
{datos_anteriores}

Campos que fallaron o están vacíos: {campos_faltantes}

Por favor analiza NUEVAMENTE la imagen con más detalle, enfocándote especialmente en los campos faltantes.

INSTRUCCIONES ESPECÍFICAS PARA ESTA SEGUNDA PASADA:
- Busca el NIT del emisor en el encabezado/membrete de la factura (números junto al nombre de la empresa)
- Busca el número de factura cerca de las palabras "N° FACTURA", "FACTURA N°", "NÚMERO DE FACTURA"
- El CUF es la cadena alfanumérica más larga de la factura, generalmente al pie
- El total es el número más grande al final de la factura
- Si la imagen es de baja calidad, intenta leer lo que puedas aunque no estés 100% seguro

Devuelve el JSON COMPLETO con TODOS los campos (no solo los faltantes):

{
  "nit_proveedor": "...",
  "proveedor": "...",
  "nit_cliente": "...",
  "cliente": "...",
  "numero_factura": "...",
  "fecha_factura": "YYYY-MM-DD",
  "codigo_autorizacion": "...",
  "subtotal": 0.00,
  "descuentos": 0.00,
  "base_imponible": 0.00,
  "iva": 0.00,
  "total": 0.00,
  "items": []
}

RESPONDE SOLO CON EL JSON. Sin explicaciones, sin markdown.
"""


def _image_to_base64(img) -> str:
    buffer = BytesIO()
    img.save(buffer, format="JPEG", quality=95)
    return base64.b64encode(buffer.getvalue()).decode("utf-8")


def _llamar_groq(b64: str, prompt: str) -> tuple[dict, dict]:
    """Llama a Groq con la imagen y el prompt. Devuelve (data, usage)."""
    payload = {
        "model": MODEL,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
                ]
            }
        ],
        "max_tokens": 2048,
        "temperature": 0.1,  # baja temperatura = más determinista
    }

    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json"
    }

    response = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers=headers,
        json=payload,
        timeout=120
    )

    if response.status_code != 200:
        raise ValueError(f"Error de Groq ({response.status_code}): {response.text}")

    resp_json = response.json()
    raw_text = resp_json["choices"][0]["message"]["content"].strip()
    usage = resp_json.get("usage", {})

    # Limpiar markdown fences
    if raw_text.startswith("```"):
        raw_text = re.sub(r"^```[a-z]*\n?", "", raw_text)
        raw_text = re.sub(r"\n?```$", "", raw_text.strip())

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as e:
        raise ValueError(
            f"El modelo no devolvio JSON valido.\nError: {e}\nRespuesta:\n{raw_text}"
        )

    return data, usage


def _campos_faltantes(data: dict) -> list[str]:
    """Devuelve lista de campos críticos que están vacíos."""
    faltantes = []
    if not data.get("numero_factura"):
        faltantes.append("numero_factura")
    if not data.get("nit_proveedor"):
        faltantes.append("nit_proveedor")
    if not data.get("fecha_factura"):
        faltantes.append("fecha_factura")
    if data.get("total") is None:
        faltantes.append("total")
    if data.get("iva") is None:
        faltantes.append("iva")
    if not data.get("codigo_autorizacion"):
        faltantes.append("codigo_autorizacion")
    return faltantes


def _fusionar_datos(original: dict, segunda: dict) -> dict:
    """
    Combina los resultados de dos pasadas.
    Para cada campo: usa el valor de la segunda pasada si el original estaba vacío,
    o si la segunda pasada tiene un valor más largo (más completo).
    """
    campos_texto = ["nit_proveedor", "proveedor", "nit_cliente", "cliente",
                    "numero_factura", "fecha_factura", "codigo_autorizacion"]
    campos_num = ["subtotal", "descuentos", "base_imponible", "iva", "total"]

    resultado = dict(original)

    for campo in campos_texto:
        val_orig = original.get(campo)
        val_nueva = segunda.get(campo)
        if not val_orig and val_nueva:
            resultado[campo] = val_nueva
        elif val_orig and val_nueva and len(str(val_nueva)) > len(str(val_orig)):
            # La segunda pasada tiene un valor más largo — probablemente más completo
            resultado[campo] = val_nueva

    for campo in campos_num:
        val_orig = original.get(campo)
        val_nueva = segunda.get(campo)
        if val_orig is None and val_nueva is not None:
            resultado[campo] = val_nueva

    # Items: usar los de la segunda pasada si la primera no tenía
    if not original.get("items") and segunda.get("items"):
        resultado["items"] = segunda["items"]

    return resultado


def _imprimir_uso(pasada: str, usage: dict):
    tokens_input  = usage.get("prompt_tokens", 0)
    tokens_output = usage.get("completion_tokens", 0)
    tokens_total  = usage.get("total_tokens", 0)
    costo_usd = (tokens_input * 0.11 + tokens_output * 0.34) / 1_000_000
    print(f"  [{pasada}] Tokens: {tokens_total:,} (in:{tokens_input:,} out:{tokens_output:,}) | Costo: ${costo_usd:.6f} USD")


def extract(images: list) -> dict:
    """
    Envía la imagen a Groq y devuelve los datos estructurados.
    Si la confianza de la primera pasada es < 60, hace una segunda pasada
    enfocada en los campos faltantes.
    """
    if not images:
        raise ValueError("No se pudo extraer ninguna imagen del archivo.")

    b64 = _image_to_base64(images[0])

    # ── Primera pasada ────────────────────────────────────────────────────────
    print("  Enviando a Groq — pasada 1...")
    data, usage1 = _llamar_groq(b64, PROMPT_PRINCIPAL)
    _imprimir_uso("Pasada 1", usage1)

    raw_ia_json = {k: v for k, v in data.items()}

    iva_inconsistente = _verificar_iva(data)
    confianza_1 = calcular_confianza(data, iva_inconsistente)
    print(f"  Confianza pasada 1: {confianza_1}%")

    # ── Segunda pasada si confianza < 60 ──────────────────────────────────────
    if confianza_1 < 60:
        faltantes = _campos_faltantes(data)
        print(f"  Confianza baja — segunda pasada. Campos faltantes: {', '.join(faltantes)}")

        datos_str = json.dumps({k: v for k, v in data.items()
                                 if k not in ("items", "raw_ia_json")},
                                ensure_ascii=False, indent=2)
        prompt_2 = PROMPT_SEGUNDA_PASADA.format(
            datos_anteriores=datos_str,
            campos_faltantes=", ".join(faltantes) if faltantes else "ninguno — revisar valores incorrectos",
        )

        try:
            data2, usage2 = _llamar_groq(b64, prompt_2)
            _imprimir_uso("Pasada 2", usage2)

            data = _fusionar_datos(data, data2)
            raw_ia_json["_segunda_pasada"] = {k: v for k, v in data2.items()
                                               if k not in ("items",)}

            iva_inconsistente = _verificar_iva(data)
            confianza_2 = calcular_confianza(data, iva_inconsistente)
            print(f"  Confianza pasada 2: {confianza_2}%")

            if confianza_2 > confianza_1:
                print(f"  Mejora: +{confianza_2 - confianza_1}pts")
            else:
                print(f"  Sin mejora adicional")

        except Exception as e:
            print(f"  Segunda pasada falló: {e} — usando resultado de pasada 1")

    data["raw_ia_json"] = raw_ia_json
    data["confianza"] = calcular_confianza(data, _verificar_iva(data))
    print(f"  Confianza final: {data['confianza']}%")

    return data


def _verificar_iva(data: dict) -> bool:
    """Retorna True si el IVA no cuadra con el 13% boliviano."""
    base = data.get("base_imponible")
    iva  = data.get("iva")
    if base and iva:
        esperado = round(float(base) * 0.13, 2)
        if abs(float(iva) - esperado) > 0.10:
            print(f"  ADVERTENCIA: IVA extraído (Bs. {iva}) difiere del calculado 13% (Bs. {esperado})")
            return True
    return False


def calcular_confianza(data: dict, iva_inconsistente: bool = False) -> int:
    """
    Calcula un score de confianza (0-100) basado en campos críticos presentes
    y consistencia matemática.

    Penalizaciones:
      - numero_factura nulo  : -20
      - nit_proveedor nulo   : -20
      - fecha_factura nulo   : -15
      - total nulo           : -15
      - iva nulo             : -10
      - base_imponible nulo  : -10
      - codigo_autorizacion nulo: -5
      - IVA inconsistente    : -5
    """
    score = 100
    if not data.get("numero_factura"):
        score -= 20
    if not data.get("nit_proveedor"):
        score -= 20
    if not data.get("fecha_factura"):
        score -= 15
    if data.get("total") is None:
        score -= 15
    if data.get("iva") is None:
        score -= 10
    if data.get("base_imponible") is None:
        score -= 10
    if not data.get("codigo_autorizacion"):
        score -= 5
    if iva_inconsistente:
        score -= 5
    return max(0, score)

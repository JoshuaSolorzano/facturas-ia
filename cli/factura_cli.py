"""
CLI para usuarios de empresa: login, procesar facturas, ver historial.
Uso: python cli/factura_cli.py <comando> [opciones]
"""
import sys
import os
import json
import logging
from datetime import date

# Asegurar que la raiz del proyecto esta en el path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

os.makedirs("logs", exist_ok=True)
logging.basicConfig(
    filename="logs/errors.log",
    level=logging.ERROR,
    format="%(asctime)s %(levelname)s %(message)s"
)

from sqlalchemy import text
from models.base import SessionLocal
from services.auth import login_usuario
from services import quota
from services.exportar_siat import generar_libro
from processor import get_images, es_xml
from extractor import extract
from extractor_xml import extract_xml
from db import insert_factura, insert_items


# ─────────────────────────────────────────────
# Sesion en memoria (mientras dure el proceso)
# ─────────────────────────────────────────────
SESSION_FILE = os.path.join(os.path.dirname(__file__), ".session.json")


def _guardar_sesion(usuario: dict):
    with open(SESSION_FILE, "w", encoding="utf-8") as f:
        json.dump(usuario, f)


def _cargar_sesion():
    if not os.path.exists(SESSION_FILE):
        return None
    with open(SESSION_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def _cerrar_sesion():
    if os.path.exists(SESSION_FILE):
        os.remove(SESSION_FILE)


def _sesion_requerida() -> dict:
    usuario = _cargar_sesion()
    if not usuario:
        print("No has iniciado sesion. Ejecuta: python cli/factura_cli.py login")
        sys.exit(1)
    return usuario


# ─────────────────────────────────────────────
# Comandos
# ─────────────────────────────────────────────

def cmd_login():
    print("\n" + "="*50)
    print("INICIAR SESION")
    print("="*50)
    email    = input("Email: ").strip()
    password = input("Password: ").strip()

    usuario = login_usuario(email, password)
    if not usuario:
        print("\nCredenciales incorrectas o usuario inactivo.")
        sys.exit(1)

    _guardar_sesion(usuario)
    print(f"\nBienvenido, {usuario['nombre']}!")
    print(f"Empresa : {usuario['empresa_nombre']}")
    print(f"Rol     : {usuario['rol']}")


def cmd_logout():
    _cerrar_sesion()
    print("Sesion cerrada.")


def cmd_procesar(args: list):
    """
    Uso: python cli/factura_cli.py procesar <archivo> [--tipo compras|ventas]
    """
    if not args:
        print("Uso: python cli/factura_cli.py procesar <archivo.pdf|.jpg|.png> [--tipo compras|ventas]")
        sys.exit(1)

    archivo    = args[0]
    tipo       = "compras"
    if "--tipo" in args:
        idx = args.index("--tipo")
        if idx + 1 < len(args):
            tipo = args[idx + 1].lower()
            if tipo not in ("compras", "ventas"):
                print("Error: --tipo debe ser 'compras' o 'ventas'")
                sys.exit(1)

    if not os.path.exists(archivo):
        print(f"Archivo no encontrado: {archivo}")
        sys.exit(1)

    usuario    = _sesion_requerida()
    empresa_id = usuario["empresa_id"]
    usuario_id = usuario["id"]

    # 1. Verificar y consumir cuota ANTES de llamar a Groq
    try:
        cuota = quota.verificar_y_consumir(empresa_id)
    except quota.EmpresaInactivaError:
        print("\nERROR: Tu empresa esta desactivada. Contacta al administrador.")
        sys.exit(1)
    except quota.EmpresaNoEncontradaError:
        print("\nERROR: Empresa no encontrada. Contacta al administrador.")
        sys.exit(1)
    except quota.SinCuotaError as e:
        print(f"\nERROR: {e}")
        sys.exit(1)

    paquete_id = cuota["paquete_id"]
    print(f"\nPaquete: {cuota['paquete_nombre']} — {cuota['facturas_restantes']} facturas restantes tras este proceso")

    print(f"\n{'='*50}")
    print(f"Procesando: {archivo}")
    print(f"Tipo      : {tipo}")
    print(f"{'='*50}")

    try:
        # 2. Extraer datos segun tipo de archivo
        try:
            if es_xml(archivo):
                print("Procesando XML del SIN (sin IA)...")
                data = extract_xml(archivo)
            else:
                images = get_images(archivo)
                data = extract(images)
        except Exception:
            quota.revertir_consumo(empresa_id, paquete_id=paquete_id)
            raise
        data["archivo_origen"] = archivo

        # 4. Guardar en BD con datos de empresa
        factura_id = insert_factura(
            data,
            empresa_id=empresa_id,
            usuario_id=usuario_id,
            tipo_factura=tipo,
            es_excedente=False,
        )
        insert_items(factura_id, data.get("items") or [])

        # 5. Resumen
        print(f"\nFACTURA PROCESADA EXITOSAMENTE")
        print(f"  ID en BD         : {factura_id}")
        print(f"  Numero factura   : {data.get('numero_factura')}")
        print(f"  Fecha            : {data.get('fecha_factura')}")
        print(f"  Proveedor        : {data.get('proveedor')}")
        print(f"  NIT proveedor    : {data.get('nit_proveedor')}")
        print(f"  Cliente          : {data.get('cliente')}")
        print(f"  Total            : Bs. {data.get('total')}")
        print(f"  Tipo             : {tipo}")
        print(f"  Incluido en plan : {cuota['paquete_nombre']}")
        print(f"  Items extraidos  : {len(data.get('items') or [])}")
        print(f"{'='*50}\n")

    except Exception as e:
        logging.exception(f"Error procesando {archivo}")
        print(f"\nERROR: {e}")
        print("Detalle guardado en logs/errors.log")
        sys.exit(1)


def cmd_historial(args: list):
    """
    Ver facturas del mes actual (o de un mes especifico).
    Uso: python cli/factura_cli.py historial [--mes 3 --anio 2026]
    """
    usuario    = _sesion_requerida()
    empresa_id = usuario["empresa_id"]

    hoy  = date.today()
    anio = hoy.year
    mes  = hoy.month

    if "--anio" in args:
        idx = args.index("--anio")
        anio = int(args[idx + 1])
    if "--mes" in args:
        idx = args.index("--mes")
        mes = int(args[idx + 1])

    with SessionLocal() as db:
        rows = db.execute(text("""
            SELECT id, numero_factura, fecha_factura, proveedor, cliente,
                   total, tipo_factura, es_excedente, fecha_proceso
            FROM facturas
            WHERE empresa_id = :empresa_id
              AND EXTRACT(YEAR  FROM fecha_proceso) = :anio
              AND EXTRACT(MONTH FROM fecha_proceso) = :mes
            ORDER BY fecha_proceso DESC
        """), {"empresa_id": empresa_id, "anio": anio, "mes": mes}).fetchall()

    print(f"\n{'='*60}")
    print(f"HISTORIAL {mes:02d}/{anio} — {usuario['empresa_nombre']}")
    print(f"{'='*60}")

    if not rows:
        print("Sin facturas en este periodo.")
    else:
        compras = [r for r in rows if r.tipo_factura == "compras"]
        ventas  = [r for r in rows if r.tipo_factura == "ventas"]

        for tipo, lista in [("COMPRAS", compras), ("VENTAS", ventas)]:
            if not lista:
                continue
            print(f"\n--- {tipo} ({len(lista)}) ---")
            for r in lista:
                excedente = " [EXC]" if r.es_excedente else ""
                print(f"  #{r.id:4d} | F-{r.numero_factura:<8} | {r.fecha_factura} | "
                      f"{(r.proveedor or r.cliente or '')[:25]:<25} | Bs. {r.total or 0:>8.2f}{excedente}")

        total_compras = sum(float(r.total or 0) for r in compras)
        total_ventas  = sum(float(r.total or 0) for r in ventas)
        print(f"\nTotal compras : Bs. {total_compras:,.2f}")
        print(f"Total ventas  : Bs. {total_ventas:,.2f}")

    # Uso del mes
    uso = _ver_uso_rapido(empresa_id, anio, mes)
    if uso:
        print(f"\nUso del plan  : {uso['facturas_plan']} facturas consumidas este ciclo")

    print()


def cmd_exportar(args: list):
    """
    Exporta libro SIAT en Excel.
    Uso: python cli/factura_cli.py exportar [--mes N --anio N] [--salida archivo.xlsx]
    """
    usuario    = _sesion_requerida()
    empresa_id = usuario["empresa_id"]

    hoy   = date.today()
    anio  = hoy.year
    mes   = hoy.month
    salida = None

    if "--anio" in args:
        anio = int(args[args.index("--anio") + 1])
    if "--mes" in args:
        mes  = int(args[args.index("--mes") + 1])
    if "--salida" in args:
        salida = args[args.index("--salida") + 1]

    if not salida:
        salida = f"libro_SIAT_{anio}_{mes:02d}.xlsx"

    print(f"Exportando libro SIAT {mes:02d}/{anio}...")
    ruta = generar_libro(empresa_id, anio, mes, salida)
    print(f"Archivo generado: {ruta}")


def _ver_uso_rapido(empresa_id: int, anio: int, mes: int):
    resumen = quota.resumen_cuota(empresa_id)
    if resumen["facturas_total"] > 0:
        return {
            "facturas_plan": resumen["facturas_usadas"],
            "facturas_excedente": 0,
        }
    return None


def cmd_quien_soy():
    usuario = _cargar_sesion()
    if not usuario:
        print("No has iniciado sesion.")
    else:
        print(f"\nUsuario : {usuario['nombre']}")
        print(f"Email   : {usuario['email']}")
        print(f"Empresa : {usuario['empresa_nombre']}")
        print(f"Rol     : {usuario['rol']}")


# ─────────────────────────────────────────────
# Punto de entrada
# ─────────────────────────────────────────────

AYUDA = """
CLI de procesamiento de facturas.
Uso: python cli/factura_cli.py <comando> [opciones]

Comandos:
  login                                  Iniciar sesion
  logout                                 Cerrar sesion
  quien-soy                              Ver sesion activa
  procesar <archivo> [--tipo compras|ventas]
                                         Procesar una factura (PDF o imagen)
  historial [--mes N --anio N]           Ver facturas del mes
  exportar  [--mes N --anio N] [--salida archivo.xlsx]
                                         Exportar libro SIAT en Excel
"""


def main():
    args = sys.argv[1:]
    if not args:
        print(AYUDA)
        sys.exit(0)

    comando = args[0]
    resto   = args[1:]

    if comando == "login":
        cmd_login()
    elif comando == "logout":
        cmd_logout()
    elif comando == "quien-soy":
        cmd_quien_soy()
    elif comando == "procesar":
        cmd_procesar(resto)
    elif comando == "historial":
        cmd_historial(resto)
    elif comando == "exportar":
        cmd_exportar(resto)
    else:
        print(f"Comando desconocido: {comando}")
        print(AYUDA)
        sys.exit(1)


if __name__ == "__main__":
    main()

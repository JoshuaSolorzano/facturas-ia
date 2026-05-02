import sys
import os
import logging

os.makedirs("logs", exist_ok=True)

logging.basicConfig(
    filename="logs/errors.log",
    level=logging.ERROR,
    format="%(asctime)s %(levelname)s %(message)s"
)

from processor import get_images, es_xml
from extractor import extract
from extractor_xml import extract_xml
from db import insert_factura, insert_items
from services import quota


def main():
    """
    Uso directo (sin login de sesion):
      python main.py <archivo> <empresa_id> [--tipo compras|ventas]

    Para uso con login de usuario usa:
      python cli/factura_cli.py procesar <archivo> [--tipo compras|ventas]
    """
    args = sys.argv[1:]

    if len(args) < 2:
        print("Uso: python main.py <ruta_factura> <empresa_id> [--tipo compras|ventas]")
        print("Para uso con login: python cli/factura_cli.py procesar <archivo>")
        sys.exit(1)

    file_path  = args[0]
    empresa_id = int(args[1])
    tipo       = "compras"

    if "--tipo" in args:
        idx  = args.index("--tipo")
        tipo = args[idx + 1].lower()

    print(f"\n{'='*50}")
    print(f"Procesando: {file_path}")
    print(f"Empresa ID: {empresa_id} | Tipo: {tipo}")
    print(f"{'='*50}")

    try:
        # 1. Verificar cuota ANTES de llamar a Groq
        try:
            cuota = quota.verificar_y_consumir(empresa_id)
        except quota.EmpresaInactivaError:
            print("ERROR: La empresa esta desactivada.")
            sys.exit(1)
        except quota.EmpresaNoEncontradaError:
            print("ERROR: Empresa no encontrada.")
            sys.exit(1)
        except quota.SinCuotaError as e:
            print(f"ERROR: {e}")
            sys.exit(1)

        print(f"Paquete: {cuota['paquete_nombre']} — {cuota['facturas_restantes']} facturas restantes")

        # 2. Extraer datos segun tipo de archivo
        try:
            if es_xml(file_path):
                print("Procesando XML del SIN (sin IA)...")
                data = extract_xml(file_path)
            else:
                images = get_images(file_path)
                data = extract(images)
        except Exception:
            quota.revertir_consumo(empresa_id, paquete_id=cuota.get("paquete_id"))
            raise
        data["archivo_origen"] = file_path

        # 3. Guardar en base de datos
        factura_id = insert_factura(
            data,
            empresa_id=empresa_id,
            tipo_factura=tipo,
            es_excedente=False,
        )
        insert_items(factura_id, data.get("items") or [])

        # 4. Mostrar resumen
        print(f"\nFACTURA PROCESADA EXITOSAMENTE")
        print(f"  ID en BD         : {factura_id}")
        print(f"  Numero factura   : {data.get('numero_factura')}")
        print(f"  Fecha            : {data.get('fecha_factura')}")
        print(f"  Proveedor        : {data.get('proveedor')}")
        print(f"  NIT proveedor    : {data.get('nit_proveedor')}")
        print(f"  Cliente          : {data.get('cliente')}")
        print(f"  Subtotal         : Bs. {data.get('subtotal')}")
        print(f"  Descuentos       : Bs. {data.get('descuentos', 0)}")
        print(f"  IVA (13%)        : Bs. {data.get('iva')}")
        print(f"  TOTAL            : Bs. {data.get('total')}")
        print(f"  Tipo             : {tipo}")
        print(f"  Paquete          : {cuota['paquete_nombre']}")
        print(f"  Items extraidos  : {len(data.get('items') or [])}")
        print(f"{'='*50}\n")

    except Exception as e:
        logging.exception(f"Error procesando {file_path}")
        print(f"\nERROR: {e}")
        print(f"Detalle guardado en logs/errors.log")
        sys.exit(1)


if __name__ == "__main__":
    main()

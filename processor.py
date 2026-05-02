import os
from pathlib import Path
from PIL import Image, ImageOps, ImageFilter, ImageEnhance
import pdf2image
from dotenv import load_dotenv

load_dotenv()

# Ruta de Poppler: se lee de .env (POPPLER_PATH) o se detecta automaticamente
_poppler_env = os.getenv("POPPLER_PATH")
_poppler_defaults = [
    r"C:\poppler\Library\bin",
    r"C:\Program Files\poppler\Library\bin",
    r"C:\Program Files\poppler\bin",
]

if _poppler_env:
    POPPLER_PATH = _poppler_env
else:
    POPPLER_PATH = next((p for p in _poppler_defaults if Path(p).exists()), _poppler_defaults[0])

EXTENSIONES_IMAGEN = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff"}

# Ancho maximo al que se redimensiona antes de enviar a Groq
OCR_MAX_WIDTH = 1400


def mejorar_imagen(img: Image.Image) -> Image.Image:
    """
    Pre-procesa una imagen para mejorar la precision del OCR:
    1. Corrige orientacion segun metadatos EXIF (fotos de celular rotadas)
    2. Convierte a escala de grises (reduce ruido de color)
    3. Mejora el contraste
    4. Recorta margenes blancos excesivos
    5. Redimensiona a OCR_MAX_WIDTH si es mas grande (reduce peso sin perder legibilidad)
    """
    # 1. Corregir orientacion EXIF
    img = ImageOps.exif_transpose(img)

    # 2. Evaluar contraste para decidir si convertir a grises
    img_rgb = img.convert("RGB")
    gris_eval = img_rgb.convert("L")
    import statistics
    pixeles = list(gris_eval.getdata())
    desviacion = statistics.stdev(pixeles[:5000])  # muestra los primeros 5000 px
    if desviacion < 40:
        # Contraste bajo — convertir a grises y mejorar contraste ayuda
        img = img_rgb.convert("L").convert("RGB")
        img = ImageEnhance.Contrast(img).enhance(1.6)
    else:
        # Contraste bueno — mantener color, solo ajuste leve
        img = img_rgb
        img = ImageEnhance.Contrast(img).enhance(1.2)

    # 4. Recortar margenes blancos (umbral 240 sobre 255)
    gris = img.convert("L")
    bbox = gris.getbbox()  # bounding box del contenido no-blanco
    if bbox:
        # Agregar un pequeno margen de 10px para no cortar texto del borde
        w, h = img.size
        x0 = max(bbox[0] - 10, 0)
        y0 = max(bbox[1] - 10, 0)
        x1 = min(bbox[2] + 10, w)
        y1 = min(bbox[3] + 10, h)
        img = img.crop((x0, y0, x1, y1))

    # 5. Redimensionar si es mas ancha que OCR_MAX_WIDTH
    if img.width > OCR_MAX_WIDTH:
        ratio = OCR_MAX_WIDTH / img.width
        nuevo_alto = int(img.height * ratio)
        img = img.resize((OCR_MAX_WIDTH, nuevo_alto), Image.LANCZOS)

    return img


def es_xml(file_path: str) -> bool:
    """Devuelve True si el archivo es un XML del SIN."""
    return Path(file_path).suffix.lower() == ".xml"


def get_images(file_path: str) -> list:
    """
    Recibe la ruta de un PDF o imagen.
    Devuelve una lista de objetos PIL.Image (una por pagina).
    Para XML usa extractor_xml directamente — no llamar esta funcion con .xml.
    """
    path = Path(file_path)

    if not path.exists():
        raise FileNotFoundError(f"Archivo no encontrado: {file_path}")

    ext = path.suffix.lower()

    if ext == ".xml":
        raise ValueError("Los archivos XML no se procesan como imagenes. Usa extractor_xml.extract_xml().")

    if ext == ".pdf":
        print(f"Convirtiendo PDF a imagenes: {path.name}")
        pages = pdf2image.convert_from_path(
            str(path),
            dpi=200,
            poppler_path=POPPLER_PATH
        )
        print(f"  {len(pages)} pagina(s) detectada(s)")
        return [mejorar_imagen(p) for p in pages]

    elif ext in EXTENSIONES_IMAGEN:
        img = Image.open(str(path))
        img = img.convert("RGB")
        return [mejorar_imagen(img)]

    else:
        raise ValueError(f"Formato no soportado: {ext}. Usa PDF, JPG, PNG, WEBP, BMP o XML.")

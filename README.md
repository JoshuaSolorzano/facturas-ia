# FacturasIA — Reconocimiento Inteligente de Facturas para Bolivia

Sistema SaaS que automatiza la transcripción de facturas mediante IA. Convierte imágenes y PDFs de facturas en datos estructurados y genera los libros de compras/ventas en formato Excel compatible con el SIN (Servicio de Impuestos Nacionales) de Bolivia.

---

## Problema que resuelve

En Bolivia, toda empresa debe transcribir manualmente sus facturas al sistema tributario. Cada factura toma entre 3 y 5 minutos de trabajo manual con alto riesgo de errores humanos. FacturasIA reduce ese tiempo a **15–30 segundos por factura** usando visión artificial con Llama 4.

---

## Demo

> Próximamente — capturas de pantalla y video de demo del flujo completo.

---

## Funcionalidades principales

- **Carga multi-formato** — JPG, PNG, WEBP, BMP, TIFF, PDF y XML (SIAT)
- **Extracción automática** — NIT, razón social, número de factura, código de autorización, fecha, subtotal, descuentos, IVA (13%) y total
- **Revisión humana** — el usuario valida y corrige los datos antes de confirmar
- **Exportación SIAT** — genera el libro de compras o ventas listo para subir al SIN
- **Deduplicación** — detecta facturas repetidas automáticamente
- **Privacidad** — las imágenes subidas se eliminan automáticamente a las 24 horas
- **Multi-empresa** — cada empresa gestiona sus propias facturas y usuarios
- **Sistema de cuotas** — planes por suscripción mensual con paquetes adicionales
- **Panel de administración** — gestión de empresas, usuarios, planes y métricas

---

## Arquitectura

```
┌─────────────────────────────────────────────┐
│              Cliente (Navegador)            │
│         FastAPI + Jinja2 Templates          │
└────────────────────┬────────────────────────┘
                     │
        ┌────────────▼────────────┐
        │     FastAPI Server      │
        │   (web/app.py)          │
        └──┬──────────┬───────────┘
           │          │
  ┌────────▼──┐  ┌────▼────────────────┐
  │ PostgreSQL│  │   Celery Workers    │
  │  (datos)  │  │  (procesamiento     │
  └───────────┘  │   async de IA)      │
                 └────────┬────────────┘
                          │
              ┌───────────▼───────────┐
              │     Groq API          │
              │  Llama 4 Scout 17B    │
              │  (extracción de datos)│
              └───────────────────────┘
```

**Stack tecnológico:**

| Capa | Tecnología |
|------|-----------|
| Web Framework | FastAPI 0.135 + Uvicorn |
| Templates | Jinja2 |
| Base de datos | PostgreSQL + SQLAlchemy 2.0 |
| IA / OCR | Groq API — `meta-llama/llama-4-scout-17b` |
| Cola de tareas | Celery 5.6 + Redis 7 |
| Procesamiento de imágenes | Pillow + pdf2image |
| Exportación Excel | openpyxl |
| Autenticación | bcrypt + passlib |

---

## Instalación local

### Requisitos previos

- Python 3.12+
- PostgreSQL 15+
- Redis 7+
- Poppler (para conversión de PDF a imagen)

### 1. Clonar el repositorio

```bash
git clone https://github.com/tu-usuario/facturasIA.git
cd facturasIA
```

### 2. Crear entorno virtual e instalar dependencias

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -r requirements.txt
```

### 3. Configurar variables de entorno

```bash
cp .env.example .env
```

Editar `.env` con tus credenciales:

```env
GROQ_API_KEY=tu_groq_api_key
SECRET_KEY=una_clave_secreta_larga_y_aleatoria

DB_HOST=localhost
DB_PORT=5432
DB_NAME=invoices_db
DB_USER=postgres
DB_PASSWORD=tu_password_seguro

REDIS_URL=redis://localhost:6379/0

# Solo Windows — ruta a los binarios de Poppler
POPPLER_PATH=C:\poppler\Library\bin
```

> Obtén tu Groq API key gratis en [console.groq.com](https://console.groq.com)

### 4. Crear la base de datos

```bash
# Crear la base de datos en PostgreSQL
psql -U postgres -c "CREATE DATABASE invoices_db;"

# Crear las tablas (ejecutar desde Python)
python -c "from models.base import Base, engine; Base.metadata.create_all(engine)"
```

### 5. Iniciar los servicios

```bash
# Terminal 1 — Servidor web
uvicorn web.app:app --reload --port 8000

# Terminal 2 — Celery worker (procesamiento IA en background)
celery -A services.celery_app worker --loglevel=info --concurrency=3
```

Abre [http://localhost:8000](http://localhost:8000) en tu navegador.

---

## Uso desde CLI

```bash
# Procesar una factura directamente
python main.py --imagen factura.jpg --empresa mi_empresa

# Ver historial
python cli/factura_cli.py historial

# Panel de administración
python cli/admin_cli.py
```

---

## Estructura del proyecto

```
facturasIA/
├── web/
│   ├── app.py              # FastAPI — rutas y endpoints
│   ├── templates/          # Plantillas Jinja2 (HTML)
│   └── static/             # CSS, JS, imágenes
├── models/
│   ├── base.py             # Configuración SQLAlchemy
│   ├── usuario.py
│   ├── empresa.py
│   ├── plan.py
│   └── uso_mensual.py
├── services/
│   ├── auth.py             # Autenticación y hashing
│   ├── quota.py            # Gestión de cuotas
│   ├── exportar_siat.py    # Generación Excel SIAT
│   ├── sin_validator.py    # Validación NIT
│   ├── celery_app.py       # Configuración Celery + Redis
│   └── tasks.py            # Tareas asíncronas
├── cli/
│   ├── factura_cli.py      # CLI para usuarios
│   └── admin_cli.py        # CLI de administración
├── tasks/
│   └── limpiar_imagenes.py # Limpieza automática de uploads
├── extractor.py            # Extracción IA con Groq
├── extractor_xml.py        # Parser XML del SIN
├── processor.py            # Preprocesamiento de imágenes
├── db.py                   # Operaciones de base de datos
├── main.py                 # Punto de entrada CLI
├── requirements.txt
└── .env.example
```

---

## Flujo de procesamiento

```
1. Usuario sube imagen/PDF
         │
         ▼
2. processor.py mejora la imagen (contraste, rotación, resolución)
         │
         ▼
3. extractor.py envía a Groq API con prompt especializado en facturas bolivianas
         │
         ▼
4. Si confianza baja → segunda pasada con prompt de corrección
         │
         ▼
5. Usuario revisa y confirma los datos extraídos
         │
         ▼
6. exportar_siat.py genera Excel con formato SIAT
         │
         ▼
7. Imagen eliminada automáticamente a las 24h
```

---

## Modelos de datos principales

| Tabla | Descripción |
|-------|-------------|
| `empresas` | Organizaciones con NIT, plan y cuota |
| `usuarios` | Cuentas con rol (admin_empresa / usuario) |
| `planes` | Tiers de suscripción con precios en Bs. |
| `paquetes` | Cuotas activas por empresa |
| `facturas` | Facturas procesadas con todos los campos extraídos |
| `items` | Líneas de detalle por factura |

---

## Variables de entorno

| Variable | Descripción | Requerida |
|----------|-------------|-----------|
| `GROQ_API_KEY` | API key de Groq (LLM) | Sí |
| `SECRET_KEY` | Clave para sesiones web | Sí |
| `DB_HOST` | Host de PostgreSQL | Sí |
| `DB_PORT` | Puerto PostgreSQL (default: 5432) | No |
| `DB_NAME` | Nombre de la base de datos | Sí |
| `DB_USER` | Usuario PostgreSQL | Sí |
| `DB_PASSWORD` | Contraseña PostgreSQL | Sí |
| `REDIS_URL` | URL de Redis (default: redis://localhost:6379/0) | No |
| `POPPLER_PATH` | Ruta a Poppler (solo Windows) | No |

---

## Seguridad

- Las contraseñas se almacenan con bcrypt
- Las imágenes de facturas se eliminan automáticamente en 24h
- Las claves API nunca se incluyen en el repositorio (ver `.env.example`)
- Sesiones con timeout de 8 horas

---

## Roadmap

- [x] MVP — carga, extracción IA, revisión y exportación Excel
- [x] Sistema multi-empresa con cuotas
- [x] Panel de administración
- [x] Soporte para facturas de compras y ventas
- [ ] Integración directa con la API del SIN
- [ ] App móvil (actualmente recomendado usar Microsoft Lens / Adobe Scan)
- [ ] Analíticas avanzadas e informes de IVA automáticos
- [ ] Soporte para otros países (Perú, Argentina, Colombia)

---

## Contribuciones

Las contribuciones son bienvenidas. Por favor abre un issue primero para discutir cambios importantes.

---

## Licencia

MIT License — ver [LICENSE](LICENSE) para más detalles.

---

## Autor

Desarrollado por **Joshua** como proyecto de portafolio.

> Construido con FastAPI, Groq Llama 4 y mucho café.

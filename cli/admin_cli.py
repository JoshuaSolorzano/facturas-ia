"""
Panel de administracion del Super Admin.
Uso: python cli/admin_cli.py <comando> [opciones]

Comandos disponibles:
  setup                    Crear el primer super admin
  crear-empresa            Registrar una nueva empresa
  listar-empresas          Ver todas las empresas
  ver-empresa <id>         Ver detalle de una empresa y sus usuarios
  cambiar-plan <id>        Cambiar el plan de una empresa
  activar <id>             Activar una empresa
  desactivar <id>          Desactivar una empresa
  crear-usuario            Crear un usuario para una empresa
  listar-usuarios <id>     Ver usuarios de una empresa
  ver-uso <id>             Ver uso mensual de una empresa
  resumen-mes              Resumen de facturacion del mes actual
"""
import sys
import os

# Agregar el directorio raiz al path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text
from models.base import SessionLocal
from services.auth import hash_password


def _separador():
    print("=" * 60)


def _planes():
    with SessionLocal() as db:
        return db.execute(text("SELECT id, nombre, facturas_incluidas, precio_mensual_bs FROM planes WHERE activo = true ORDER BY id")).fetchall()


# ============================================================
# SETUP INICIAL
# ============================================================
def cmd_setup():
    """Crear el primer super admin del sistema."""
    _separador()
    print("CONFIGURACION INICIAL — Crear Super Admin")
    _separador()

    nombre   = input("Nombre completo: ").strip()
    email    = input("Email: ").strip()
    password = input("Password: ").strip()

    if not nombre or not email or not password:
        print("ERROR: Todos los campos son obligatorios.")
        return

    with SessionLocal() as db:
        existe = db.execute(text("SELECT id FROM super_admins WHERE email = :e"), {"e": email}).fetchone()
        if existe:
            print(f"ERROR: Ya existe un super admin con el email {email}")
            return

        db.execute(text("""
            INSERT INTO super_admins (nombre, email, password_hash)
            VALUES (:nombre, :email, :password_hash)
        """), {"nombre": nombre, "email": email, "password_hash": hash_password(password)})
        db.commit()

    print(f"\nSuper admin creado exitosamente.")
    print(f"  Email: {email}")
    print(f"  Puedes hacer login con estas credenciales.")


# ============================================================
# EMPRESAS
# ============================================================
def cmd_crear_empresa():
    """Registrar una nueva empresa cliente."""
    _separador()
    print("CREAR NUEVA EMPRESA")
    _separador()

    nombre  = input("Nombre de la empresa: ").strip()
    nit     = input("NIT (opcional, Enter para omitir): ").strip() or None
    email   = input("Email de contacto: ").strip()
    telefono = input("Telefono (opcional): ").strip() or None
    notas   = input("Notas internas (opcional): ").strip() or None

    # Mostrar planes disponibles
    planes = _planes()
    print("\nPlanes disponibles:")
    for p in planes:
        limite = f"{p.facturas_incluidas} facturas" if p.facturas_incluidas else "ilimitado (pay as you go)"
        print(f"  [{p.id}] {p.nombre.upper()} — {limite} — Bs. {p.precio_mensual_bs}/mes")

    plan_id = input("\nID del plan: ").strip()

    if not nombre or not email or not plan_id:
        print("ERROR: Nombre, email y plan son obligatorios.")
        return

    if not plan_id.isdigit():
        print("ERROR: El ID del plan debe ser un numero.")
        return

    with SessionLocal() as db:
        existe = db.execute(text("SELECT id FROM empresas WHERE email_contacto = :e"), {"e": email}).fetchone()
        if existe:
            print(f"ERROR: Ya existe una empresa con el email {email}")
            return

        result = db.execute(text("""
            INSERT INTO empresas (nombre, nit, email_contacto, telefono, plan_id, notas)
            VALUES (:nombre, :nit, :email, :telefono, :plan_id, :notas)
            RETURNING id
        """), {"nombre": nombre, "nit": nit, "email": email,
               "telefono": telefono, "plan_id": int(plan_id), "notas": notas})
        empresa_id = result.fetchone().id
        db.commit()

    _separador()
    print(f"Empresa creada exitosamente.")
    print(f"  ID      : {empresa_id}")
    print(f"  Nombre  : {nombre}")
    print(f"  Email   : {email}")
    print(f"  Plan ID : {plan_id}")
    print(f"\nAhora puedes crear usuarios para esta empresa con:")
    print(f"  python cli/admin_cli.py crear-usuario")


def cmd_listar_empresas():
    """Ver todas las empresas registradas."""
    with SessionLocal() as db:
        rows = db.execute(text("""
            SELECT e.id, e.nombre, e.email_contacto, p.nombre AS plan,
                   e.activa, e.creado_en,
                   COUNT(u.id) AS num_usuarios
            FROM empresas e
            JOIN planes p ON p.id = e.plan_id
            LEFT JOIN usuarios u ON u.empresa_id = e.id
            GROUP BY e.id, p.nombre
            ORDER BY e.id
        """)).fetchall()

    _separador()
    print(f"{'ID':<5} {'NOMBRE':<30} {'PLAN':<15} {'USUARIOS':<10} {'ACTIVA':<8} {'CREADA'}")
    _separador()
    for r in rows:
        estado = "SI" if r.activa else "NO"
        fecha  = r.creado_en.strftime("%Y-%m-%d")
        print(f"{r.id:<5} {r.nombre:<30} {r.plan:<15} {r.num_usuarios:<10} {estado:<8} {fecha}")
    _separador()
    print(f"Total: {len(rows)} empresas")


def cmd_ver_empresa(empresa_id: int):
    """Ver detalle completo de una empresa."""
    with SessionLocal() as db:
        empresa = db.execute(text("""
            SELECT e.*, p.nombre AS plan_nombre, p.facturas_incluidas, p.precio_mensual_bs
            FROM empresas e JOIN planes p ON p.id = e.plan_id
            WHERE e.id = :id
        """), {"id": empresa_id}).fetchone()

        if not empresa:
            print(f"ERROR: No existe empresa con ID {empresa_id}")
            return

        usuarios = db.execute(text("""
            SELECT id, nombre, email, rol, activo, ultimo_acceso
            FROM usuarios WHERE empresa_id = :id ORDER BY id
        """), {"id": empresa_id}).fetchall()

        from datetime import date
        hoy = date.today()

    _separador()
    print(f"EMPRESA: {empresa.nombre}")
    _separador()
    print(f"  ID             : {empresa.id}")
    print(f"  NIT            : {empresa.nit or '—'}")
    print(f"  Email          : {empresa.email_contacto}")
    print(f"  Telefono       : {empresa.telefono or '—'}")
    print(f"  Plan           : {empresa.plan_nombre.upper()} ({empresa.facturas_incluidas or 'ilimitado'} facturas | Bs. {empresa.precio_mensual_bs}/mes)")
    print(f"  Estado         : {'ACTIVA' if empresa.activa else 'INACTIVA'}")
    print(f"  Registrada el  : {empresa.creado_en.strftime('%Y-%m-%d')}")
    print(f"  Notas          : {empresa.notas or '—'}")

    from services import quota as _quota
    resumen = _quota.resumen_cuota(empresa_id)
    print(f"\nSALDO DE PAQUETES:")
    print(f"  Facturas disponibles  : {resumen['facturas_disponibles']}")
    print(f"  Facturas consumidas   : {resumen['facturas_usadas']}")
    if resumen['proxima_expiracion']:
        print(f"  Proxima expiracion    : {resumen['proxima_expiracion']} ({resumen['dias_hasta_expiracion']} dias)")

    print(f"\nUSUARIOS ({len(usuarios)}):")
    if usuarios:
        print(f"  {'ID':<5} {'NOMBRE':<25} {'EMAIL':<30} {'ROL':<15} {'ACTIVO'}")
        for u in usuarios:
            print(f"  {u.id:<5} {u.nombre:<25} {u.email:<30} {u.rol:<15} {'SI' if u.activo else 'NO'}")
    else:
        print("  Sin usuarios. Crea uno con: python cli/admin_cli.py crear-usuario")


def cmd_cambiar_plan(empresa_id: int):
    """Cambiar el plan de una empresa."""
    planes = _planes()
    print("\nPlanes disponibles:")
    for p in planes:
        limite = f"{p.facturas_incluidas} facturas" if p.facturas_incluidas else "ilimitado"
        print(f"  [{p.id}] {p.nombre.upper()} — {limite} — Bs. {p.precio_mensual_bs}/mes")

    nuevo_plan_id = input("\nNuevo ID de plan: ").strip()

    if not nuevo_plan_id.isdigit():
        print("ERROR: El ID del plan debe ser un numero.")
        return

    with SessionLocal() as db:
        db.execute(text("""
            UPDATE empresas SET plan_id = :plan_id, actualizado_en = NOW()
            WHERE id = :id
        """), {"plan_id": int(nuevo_plan_id), "id": empresa_id})
        db.commit()

    print(f"Plan actualizado correctamente para empresa {empresa_id}.")


def cmd_activar(empresa_id: int):
    with SessionLocal() as db:
        db.execute(text("UPDATE empresas SET activa = true, actualizado_en = NOW() WHERE id = :id"), {"id": empresa_id})
        db.commit()
    print(f"Empresa {empresa_id} activada.")


def cmd_desactivar(empresa_id: int):
    confirmar = input(f"Confirmar desactivacion de empresa {empresa_id}? (s/n): ").strip().lower()
    if confirmar != "s":
        print("Cancelado.")
        return
    with SessionLocal() as db:
        db.execute(text("UPDATE empresas SET activa = false, actualizado_en = NOW() WHERE id = :id"), {"id": empresa_id})
        db.commit()
    print(f"Empresa {empresa_id} desactivada.")


# ============================================================
# USUARIOS
# ============================================================
def cmd_crear_usuario():
    """Crear un usuario para una empresa."""
    _separador()
    print("CREAR USUARIO")
    _separador()

    empresa_id = input("ID de la empresa: ").strip()
    nombre     = input("Nombre completo: ").strip()
    email      = input("Email: ").strip()
    password   = input("Password: ").strip()
    print("Roles: [1] usuario  [2] admin_empresa")
    rol_opcion = input("Rol (Enter = usuario): ").strip()
    rol = "admin_empresa" if rol_opcion == "2" else "usuario"

    if not empresa_id or not nombre or not email or not password:
        print("ERROR: Todos los campos son obligatorios.")
        return

    with SessionLocal() as db:
        empresa = db.execute(text("SELECT id, nombre FROM empresas WHERE id = :id"), {"id": int(empresa_id)}).fetchone()
        if not empresa:
            print(f"ERROR: No existe empresa con ID {empresa_id}")
            return

        existe = db.execute(text("SELECT id FROM usuarios WHERE email = :e"), {"e": email}).fetchone()
        if existe:
            print(f"ERROR: Ya existe un usuario con el email {email}")
            return

        result = db.execute(text("""
            INSERT INTO usuarios (empresa_id, nombre, email, password_hash, rol)
            VALUES (:empresa_id, :nombre, :email, :password_hash, :rol)
            RETURNING id
        """), {"empresa_id": int(empresa_id), "nombre": nombre, "email": email,
               "password_hash": hash_password(password), "rol": rol})
        usuario_id = result.fetchone().id
        db.commit()

    _separador()
    print(f"Usuario creado exitosamente.")
    print(f"  ID       : {usuario_id}")
    print(f"  Empresa  : {empresa.nombre}")
    print(f"  Nombre   : {nombre}")
    print(f"  Email    : {email}")
    print(f"  Rol      : {rol}")


# ============================================================
# REPORTES DE USO
# ============================================================
def cmd_ver_uso(empresa_id: int):
    """Ver paquetes (activos, expirados y cancelados) de una empresa."""
    with SessionLocal() as db:
        empresa = db.execute(text("SELECT nombre FROM empresas WHERE id = :id"), {"id": empresa_id}).fetchone()
        if not empresa:
            print(f"ERROR: No existe empresa con ID {empresa_id}")
            return
        rows = db.execute(text("""
            SELECT nombre, facturas_total, facturas_usadas, precio_bs,
                   fecha_compra, fecha_expira, activo,
                   (fecha_expira >= CURRENT_DATE AND activo AND facturas_usadas < facturas_total) AS vigente
            FROM paquetes
            WHERE empresa_id = :id
            ORDER BY fecha_compra DESC, id DESC
            LIMIT 20
        """), {"id": empresa_id}).fetchall()

    _separador()
    print(f"PAQUETES — {empresa.nombre}")
    _separador()
    print(f"{'NOMBRE':<20} {'TOTAL':<7} {'USADAS':<7} {'PRECIO Bs.':<12} {'COMPRA':<12} {'EXPIRA':<12} {'ESTADO'}")
    _separador()

    for r in rows:
        if not r.activo:
            estado = "CANCELADO"
        elif r.vigente:
            restantes = r.facturas_total - r.facturas_usadas
            estado = f"ACTIVO ({restantes} rest.)"
        else:
            estado = "EXPIRADO"
        print(f"{r.nombre:<20} {r.facturas_total:<7} {r.facturas_usadas:<7} {float(r.precio_bs):<12.2f} {str(r.fecha_compra):<12} {str(r.fecha_expira):<12} {estado}")


def cmd_resumen_mes():
    """Resumen de saldo de paquetes activos para todas las empresas."""
    with SessionLocal() as db:
        rows = db.execute(text("""
            SELECT
                e.id, e.nombre, p.nombre AS plan,
                COALESCE((
                    SELECT SUM(facturas_total - facturas_usadas)
                    FROM paquetes pk
                    WHERE pk.empresa_id = e.id
                      AND pk.activo = TRUE
                      AND pk.fecha_expira >= CURRENT_DATE
                      AND pk.facturas_usadas < pk.facturas_total
                ), 0) AS facturas_disponibles
            FROM empresas e
            JOIN planes p ON p.id = e.plan_id
            WHERE e.activa = true
            ORDER BY e.id
        """)).fetchall()

    _separador()
    print(f"SALDO DE PAQUETES — TODAS LAS EMPRESAS")
    _separador()
    print(f"{'ID':<5} {'EMPRESA':<28} {'PLAN':<15} {'DISPONIBLES'}")
    _separador()
    for r in rows:
        print(f"{r.id:<5} {r.nombre:<28} {r.plan:<15} {r.facturas_disponibles}")


# ============================================================
# MAIN
# ============================================================
def main():
    args = sys.argv[1:]

    if not args:
        print(__doc__)
        return

    cmd = args[0]

    if cmd == "setup":
        cmd_setup()
    elif cmd == "crear-empresa":
        cmd_crear_empresa()
    elif cmd == "listar-empresas":
        cmd_listar_empresas()
    elif cmd == "ver-empresa":
        if len(args) < 2:
            print("Uso: python cli/admin_cli.py ver-empresa <id>")
        else:
            cmd_ver_empresa(int(args[1]))
    elif cmd == "cambiar-plan":
        if len(args) < 2:
            print("Uso: python cli/admin_cli.py cambiar-plan <id>")
        else:
            cmd_cambiar_plan(int(args[1]))
    elif cmd == "activar":
        if len(args) < 2:
            print("Uso: python cli/admin_cli.py activar <id>")
        else:
            cmd_activar(int(args[1]))
    elif cmd == "desactivar":
        if len(args) < 2:
            print("Uso: python cli/admin_cli.py desactivar <id>")
        else:
            cmd_desactivar(int(args[1]))
    elif cmd == "crear-usuario":
        cmd_crear_usuario()
    elif cmd == "listar-usuarios":
        if len(args) < 2:
            print("Uso: python cli/admin_cli.py listar-usuarios <empresa_id>")
        else:
            cmd_ver_empresa(int(args[1]))
    elif cmd == "ver-uso":
        if len(args) < 2:
            print("Uso: python cli/admin_cli.py ver-uso <empresa_id>")
        else:
            cmd_ver_uso(int(args[1]))
    elif cmd == "resumen-mes":
        cmd_resumen_mes()
    else:
        print(f"Comando desconocido: {cmd}")
        print(__doc__)


if __name__ == "__main__":
    main()

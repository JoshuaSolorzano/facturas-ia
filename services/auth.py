"""
Autenticacion: hash de passwords y verificacion.
"""
import bcrypt
from sqlalchemy import text
from models.base import SessionLocal


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))


def login_usuario(email: str, password: str):
    """
    Verifica credenciales de un usuario de empresa.
    Retorna dict con datos del usuario o None si es invalido.
    """
    with SessionLocal() as db:
        row = db.execute(text("""
            SELECT u.id, u.nombre, u.email, u.password_hash,
                   u.rol, u.activo, u.empresa_id, e.nombre AS empresa_nombre
            FROM usuarios u
            JOIN empresas e ON e.id = u.empresa_id
            WHERE u.email = :email
        """), {"email": email}).fetchone()

        if not row:
            return None
        if not row.activo:
            return None
        if not verify_password(password, row.password_hash):
            return None

        # Actualizar ultimo acceso
        db.execute(text("""
            UPDATE usuarios SET ultimo_acceso = NOW() WHERE id = :id
        """), {"id": row.id})
        db.commit()

        return {
            "id":              row.id,
            "nombre":          row.nombre,
            "email":           row.email,
            "rol":             row.rol,
            "empresa_id":      row.empresa_id,
            "empresa_nombre":  row.empresa_nombre,
        }


def login_super_admin(email: str, password: str):
    """
    Verifica credenciales del super admin.
    """
    with SessionLocal() as db:
        row = db.execute(text("""
            SELECT id, nombre, email, password_hash, activo
            FROM super_admins WHERE email = :email
        """), {"email": email}).fetchone()

        if not row or not row.activo:
            return None
        if not verify_password(password, row.password_hash):
            return None

        return {"id": row.id, "nombre": row.nombre, "email": row.email}

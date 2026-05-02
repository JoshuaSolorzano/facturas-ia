from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from .base import Base


class Usuario(Base):
    __tablename__ = "usuarios"

    id              = Column(Integer, primary_key=True)
    empresa_id      = Column(Integer, ForeignKey("empresas.id"), nullable=False)
    nombre          = Column(String(200), nullable=False)
    email           = Column(String(200), nullable=False, unique=True)
    password_hash   = Column(String(200), nullable=False)
    rol             = Column(String(20), nullable=False, default="usuario")  # 'admin_empresa' | 'usuario'
    activo          = Column(Boolean, nullable=False, default=True)
    ultimo_acceso   = Column(DateTime, nullable=True)
    creado_en       = Column(DateTime, server_default=func.now())

    empresa = relationship("Empresa", back_populates="usuarios")

    def __repr__(self):
        return f"<Usuario {self.id}: {self.nombre} | {self.email} | Empresa: {self.empresa_id}>"

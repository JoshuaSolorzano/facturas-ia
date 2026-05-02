from sqlalchemy import Column, Integer, String, Boolean, Date, DateTime, Text, ForeignKey
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from .base import Base


class Empresa(Base):
    __tablename__ = "empresas"

    id              = Column(Integer, primary_key=True)
    nombre          = Column(String(200), nullable=False)
    nit             = Column(String(20))
    email_contacto  = Column(String(200), nullable=False, unique=True)
    telefono        = Column(String(30))
    plan_id         = Column(Integer, ForeignKey("planes.id"), nullable=False)
    activa          = Column(Boolean, nullable=False, default=True)
    fecha_inicio    = Column(Date, server_default=func.current_date())
    notas           = Column(Text)
    creado_en       = Column(DateTime, server_default=func.now())
    actualizado_en  = Column(DateTime, server_default=func.now(), onupdate=func.now())

    plan     = relationship("Plan")
    usuarios = relationship("Usuario", back_populates="empresa", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Empresa {self.id}: {self.nombre} | Plan: {self.plan_id} | Activa: {self.activa}>"

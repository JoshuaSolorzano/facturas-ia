from sqlalchemy import Column, Integer, String, Numeric, Boolean, DateTime
from sqlalchemy.sql import func
from .base import Base


class Plan(Base):
    __tablename__ = "planes"

    id                  = Column(Integer, primary_key=True)
    nombre              = Column(String(50), nullable=False)
    facturas_incluidas  = Column(Integer, nullable=True)   # NULL = paygo
    precio_mensual_bs   = Column(Numeric(10, 2), nullable=False)
    precio_excedente_bs = Column(Numeric(6, 2), nullable=False, default=2.00)
    activo              = Column(Boolean, nullable=False, default=True)
    creado_en           = Column(DateTime, server_default=func.now())

    def __repr__(self):
        limite = self.facturas_incluidas or "ilimitado"
        return f"<Plan {self.nombre} | {limite} facturas | Bs.{self.precio_mensual_bs}>"

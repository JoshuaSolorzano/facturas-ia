from sqlalchemy import Column, Integer, SmallInteger, Boolean, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from .base import Base


class UsoMensual(Base):
    __tablename__ = "uso_mensual"

    id                  = Column(Integer, primary_key=True)
    empresa_id          = Column(Integer, ForeignKey("empresas.id"), nullable=False)
    anio                = Column(SmallInteger, nullable=False)
    mes                 = Column(SmallInteger, nullable=False)
    facturas_plan       = Column(Integer, nullable=False, default=0)
    facturas_excedente  = Column(Integer, nullable=False, default=0)
    cerrado             = Column(Boolean, nullable=False, default=False)
    creado_en           = Column(DateTime, server_default=func.now())
    actualizado_en      = Column(DateTime, server_default=func.now(), onupdate=func.now())

    empresa = relationship("Empresa")

    __table_args__ = (
        UniqueConstraint("empresa_id", "anio", "mes", name="uq_empresa_mes"),
    )

    @property
    def total_facturas(self):
        return self.facturas_plan + self.facturas_excedente

    def __repr__(self):
        return f"<UsoMensual empresa={self.empresa_id} {self.anio}/{self.mes:02d} plan={self.facturas_plan} excedente={self.facturas_excedente}>"

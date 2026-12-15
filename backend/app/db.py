"""Modelo de dados (SQLAlchemy 2)."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    JSON,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from . import config


class Base(DeclarativeBase):
    pass


class PrecoReferencia(Base):
    """Um insumo ou composição de uma base oficial ou própria.

    Unifica SINAPI, SICRO, EMOP, SCO-Rio, bases de prefeituras e bases próprias.
    """

    __tablename__ = "precos_referencia"

    id: Mapped[int] = mapped_column(primary_key=True)
    fonte: Mapped[str] = mapped_column(String(40), index=True)  # SINAPI, SICRO, EMOP, SCO, PROPRIA...
    codigo: Mapped[str] = mapped_column(String(60), index=True)
    descricao: Mapped[str] = mapped_column(Text)
    unidade: Mapped[str] = mapped_column(String(20))
    preco_desonerado: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    preco_nao_desonerado: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    uf: Mapped[str] = mapped_column(String(2), default="RJ")
    data_base: Mapped[str] = mapped_column(String(7), default="")  # AAAA-MM
    tipo: Mapped[str] = mapped_column(String(20), default="composicao")  # composicao | insumo


class Projeto(Base):
    __tablename__ = "projetos"

    id: Mapped[int] = mapped_column(primary_key=True)
    nome: Mapped[str] = mapped_column(String(200))
    orgao: Mapped[str] = mapped_column(String(200), default="")
    uf: Mapped[str] = mapped_column(String(2), default="RJ")
    data_base: Mapped[str] = mapped_column(String(7), default="")
    desonerado: Mapped[bool] = mapped_column(default=False)
    fontes_prioritarias: Mapped[list] = mapped_column(JSON, default=lambda: ["SINAPI", "EMOP", "SCO", "SICRO"])
    bdi: Mapped[dict] = mapped_column(JSON, default=dict)
    analise: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    documentos: Mapped[list["Documento"]] = relationship(back_populates="projeto", cascade="all, delete-orphan")
    itens: Mapped[list["ItemOrcamento"]] = relationship(
        back_populates="projeto", cascade="all, delete-orphan", order_by="ItemOrcamento.ordem"
    )


class Documento(Base):
    __tablename__ = "documentos"

    id: Mapped[int] = mapped_column(primary_key=True)
    projeto_id: Mapped[int] = mapped_column(ForeignKey("projetos.id"))
    nome: Mapped[str] = mapped_column(String(255))
    tipo: Mapped[str] = mapped_column(String(40))  # edital, termo_referencia, memorial, projeto, planilha, outro
    caminho: Mapped[str] = mapped_column(String(500))
    paginas: Mapped[int] = mapped_column(Integer, default=0)
    texto: Mapped[str] = mapped_column(Text, default="")

    projeto: Mapped[Projeto] = relationship(back_populates="documentos")


class ItemOrcamento(Base):
    __tablename__ = "itens_orcamento"

    id: Mapped[int] = mapped_column(primary_key=True)
    projeto_id: Mapped[int] = mapped_column(ForeignKey("projetos.id"))
    ordem: Mapped[int] = mapped_column(Integer, default=0)
    item: Mapped[str] = mapped_column(String(30), default="")  # numeração (1.1, 2.3.4...)
    descricao: Mapped[str] = mapped_column(Text)
    unidade: Mapped[str] = mapped_column(String(20), default="")
    quantidade: Mapped[float] = mapped_column(Float, default=0.0)
    disciplina: Mapped[str] = mapped_column(String(80), default="")
    origem_quantidade: Mapped[str] = mapped_column(Text, default="")  # memória/premissa da quantidade
    # Referência indicada no edital (se houver)
    fonte_edital: Mapped[str] = mapped_column(String(40), default="")
    codigo_edital: Mapped[str] = mapped_column(String(60), default="")
    preco_edital: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    # Referência escolhida pelo sistema/usuário
    fonte: Mapped[str] = mapped_column(String(40), default="")
    codigo: Mapped[str] = mapped_column(String(60), default="")
    descricao_referencia: Mapped[str] = mapped_column(Text, default="")
    custo_unitario: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    metodo_preco: Mapped[str] = mapped_column(String(30), default="")  # codigo, similaridade, historico, manual
    confianca: Mapped[float] = mapped_column(Float, default=0.0)
    candidatos: Mapped[list] = mapped_column(JSON, default=list)
    alertas: Mapped[list] = mapped_column(JSON, default=list)
    confirmado: Mapped[bool] = mapped_column(default=False)

    projeto: Mapped[Projeto] = relationship(back_populates="itens")


class OrcamentoHistorico(Base):
    """Linhas de orçamentos antigos, usadas para treinar o modelo de ML."""

    __tablename__ = "orcamentos_historicos"

    id: Mapped[int] = mapped_column(primary_key=True)
    origem: Mapped[str] = mapped_column(String(255), default="")  # nome da obra/arquivo
    descricao: Mapped[str] = mapped_column(Text)
    unidade: Mapped[str] = mapped_column(String(20), default="")
    custo_unitario: Mapped[float] = mapped_column(Float)
    data_base: Mapped[str] = mapped_column(String(7), default="")
    uf: Mapped[str] = mapped_column(String(2), default="RJ")


engine = create_engine(config.DB_URL, future=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def init_db() -> None:
    if config.DB_URL.startswith("sqlite:///"):
        from pathlib import Path

        Path(config.DB_URL.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(engine)


def get_session():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()

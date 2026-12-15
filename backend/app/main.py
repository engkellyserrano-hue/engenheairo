"""API do EngenheAIro: análise de editais/projetos e montagem de orçamentos."""
from __future__ import annotations

import io
import os
import re
import uuid
from contextlib import asynccontextmanager
from typing import Optional

import pandas as pd
from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from . import config
from .db import Documento, ItemOrcamento, OrcamentoHistorico, PrecoReferencia, Projeto, get_session, init_db
from .services import ia
from .services.bases_preco import FONTES_CONHECIDAS, importar_historico, importar_planilha
from .services.documentos import ler_pdf, planilha_para_texto
from .services.exportar import gerar_xlsx
from .services.orcamento import BDI_PADRAO, FAIXAS_BDI_TCU, auditar_itens, calcular_bdi, resumo_orcamento
from .services.precificacao import _indice, invalidar_cache, precificar_projeto
from .services.texto import normalizar_unidade, parse_numero_br, sem_acentos

@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    config.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    yield


app = FastAPI(title="EngenheAIro", description="Análise de editais e orçamentos de obras com IA e ML", lifespan=lifespan)


# ---------------------------------------------------------------- utilidades


def _projeto(session: Session, projeto_id: int) -> Projeto:
    p = session.get(Projeto, projeto_id)
    if not p:
        raise HTTPException(404, "Projeto não encontrado.")
    return p


def _item_dict(i: ItemOrcamento) -> dict:
    return {
        "id": i.id, "ordem": i.ordem, "item": i.item, "descricao": i.descricao, "unidade": i.unidade,
        "quantidade": i.quantidade, "disciplina": i.disciplina, "origem_quantidade": i.origem_quantidade,
        "fonte_edital": i.fonte_edital, "codigo_edital": i.codigo_edital, "preco_edital": i.preco_edital,
        "fonte": i.fonte, "codigo": i.codigo, "descricao_referencia": i.descricao_referencia,
        "custo_unitario": i.custo_unitario, "metodo_preco": i.metodo_preco, "confianca": i.confianca,
        "candidatos": i.candidatos or [], "alertas": i.alertas or [], "confirmado": i.confirmado,
    }


def _projeto_dict(p: Projeto, completo: bool = False) -> dict:
    d = {
        "id": p.id, "nome": p.nome, "orgao": p.orgao, "uf": p.uf, "data_base": p.data_base,
        "desonerado": p.desonerado, "fontes_prioritarias": p.fontes_prioritarias, "bdi": p.bdi or {},
        "criado_em": p.criado_em.isoformat() if p.criado_em else None, "n_itens": len(p.itens),
        "n_documentos": len(p.documentos), "tem_analise": bool(p.analise),
    }
    if completo:
        d["analise"] = p.analise
        d["documentos"] = [{"id": doc.id, "nome": doc.nome, "tipo": doc.tipo, "paginas": doc.paginas} for doc in p.documentos]
    return d


def _ia_configurada() -> bool:
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    return os.path.isdir(os.path.expanduser("~/.config/anthropic"))


# ---------------------------------------------------------------- status


@app.get("/api/status")
def status(session: Session = Depends(get_session)):
    por_fonte = session.execute(
        select(PrecoReferencia.fonte, PrecoReferencia.uf, PrecoReferencia.data_base, func.count())
        .group_by(PrecoReferencia.fonte, PrecoReferencia.uf, PrecoReferencia.data_base)
    ).all()
    return {
        "ia_configurada": _ia_configurada(),
        "modelo": config.MODEL,
        "bases": [{"fonte": f, "uf": uf, "data_base": db, "itens": n} for f, uf, db, n in por_fonte],
        "historico_itens": session.scalar(select(func.count()).select_from(OrcamentoHistorico)) or 0,
        "fontes_conhecidas": FONTES_CONHECIDAS,
        "tipos_obra": {k: v["nome"] for k, v in FAIXAS_BDI_TCU.items()},
    }


# ---------------------------------------------------------------- bases de preço


@app.post("/api/bases/importar")
async def importar_base(
    arquivo: UploadFile = File(...),
    fonte: str = Form(...),
    uf: str = Form("RJ"),
    data_base: str = Form(""),
    regime: str = Form("nao_desonerado"),
    substituir: bool = Form(True),
    session: Session = Depends(get_session),
):
    conteudo = await arquivo.read()
    try:
        res = importar_planilha(conteudo, arquivo.filename or "base.csv", regime_preco_unico=regime)
    except ValueError as e:
        raise HTTPException(400, str(e))
    fonte = fonte.upper().strip()
    uf = uf.upper().strip()[:2]
    existentes = {}
    if substituir:
        session.execute(
            delete(PrecoReferencia).where(
                PrecoReferencia.fonte == fonte, PrecoReferencia.uf == uf, PrecoReferencia.data_base == data_base
            )
        )
    else:
        # Mesclar: permite juntar o arquivo desonerado e o não desonerado da mesma base
        for r in session.scalars(
            select(PrecoReferencia).where(
                PrecoReferencia.fonte == fonte, PrecoReferencia.uf == uf, PrecoReferencia.data_base == data_base
            )
        ):
            existentes[r.codigo] = r
    novos = 0
    for l in res.linhas:
        r = existentes.get(l["codigo"])
        if r:
            r.preco_desonerado = l["preco_desonerado"] if l["preco_desonerado"] is not None else r.preco_desonerado
            r.preco_nao_desonerado = (
                l["preco_nao_desonerado"] if l["preco_nao_desonerado"] is not None else r.preco_nao_desonerado
            )
        else:
            session.add(PrecoReferencia(fonte=fonte, uf=uf, data_base=data_base, **l))
            novos += 1
    session.commit()
    invalidar_cache()
    return {"importados": len(res.linhas), "novos": novos, "ignorados": res.ignoradas, "mapeamento": res.mapeamento, "avisos": res.avisos}


@app.delete("/api/bases")
def remover_base(fonte: str, uf: str = "RJ", data_base: str = "", session: Session = Depends(get_session)):
    r = session.execute(
        delete(PrecoReferencia).where(
            PrecoReferencia.fonte == fonte.upper(), PrecoReferencia.uf == uf.upper(), PrecoReferencia.data_base == data_base
        )
    )
    session.commit()
    invalidar_cache()
    return {"removidos": r.rowcount}


@app.get("/api/bases/buscar")
def buscar_base(
    q: str, unidade: str = "", uf: str = "RJ", fontes: str = "", desonerado: bool = False, k: int = 10,
    session: Session = Depends(get_session),
):
    lista = [f for f in fontes.split(",") if f] or None
    return [c.to_dict() for c in _indice(session, uf.upper()).buscar(q, unidade, lista, desonerado, k=min(k, 50))]


@app.post("/api/historico/importar")
async def importar_hist(
    arquivo: UploadFile = File(...), origem: str = Form(""), data_base: str = Form(""), uf: str = Form("RJ"),
    session: Session = Depends(get_session),
):
    conteudo = await arquivo.read()
    try:
        linhas = importar_historico(conteudo, arquivo.filename or "historico.csv")
    except (ValueError, StopIteration) as e:
        raise HTTPException(400, str(e) or "Planilha de histórico sem as colunas esperadas.")
    for l in linhas:
        session.add(OrcamentoHistorico(origem=origem or arquivo.filename or "", data_base=data_base, uf=uf.upper()[:2], **l))
    session.commit()
    invalidar_cache()
    return {"importados": len(linhas)}


# ---------------------------------------------------------------- projetos


class ProjetoIn(BaseModel):
    nome: str
    orgao: str = ""
    uf: str = "RJ"
    data_base: str = ""
    desonerado: bool = False
    fontes_prioritarias: list[str] = ["SINAPI", "EMOP", "SCO", "SICRO"]


class ProjetoPatch(BaseModel):
    nome: Optional[str] = None
    orgao: Optional[str] = None
    uf: Optional[str] = None
    data_base: Optional[str] = None
    desonerado: Optional[bool] = None
    fontes_prioritarias: Optional[list[str]] = None


@app.get("/api/projetos")
def listar_projetos(session: Session = Depends(get_session)):
    return [_projeto_dict(p) for p in session.scalars(select(Projeto).order_by(Projeto.id.desc()))]


@app.post("/api/projetos")
def criar_projeto(dados: ProjetoIn, session: Session = Depends(get_session)):
    p = Projeto(**dados.model_dump(), bdi=dict(BDI_PADRAO))
    p.uf = p.uf.upper()[:2]
    p.fontes_prioritarias = [f.upper() for f in p.fontes_prioritarias]
    session.add(p)
    session.commit()
    return _projeto_dict(p, completo=True)


@app.get("/api/projetos/{projeto_id}")
def obter_projeto(projeto_id: int, session: Session = Depends(get_session)):
    return _projeto_dict(_projeto(session, projeto_id), completo=True)


@app.patch("/api/projetos/{projeto_id}")
def editar_projeto(projeto_id: int, dados: ProjetoPatch, session: Session = Depends(get_session)):
    p = _projeto(session, projeto_id)
    for k, v in dados.model_dump(exclude_none=True).items():
        if k == "fontes_prioritarias":
            v = [f.upper() for f in v]
        setattr(p, k, v)
    session.commit()
    return _projeto_dict(p, completo=True)


@app.delete("/api/projetos/{projeto_id}")
def remover_projeto(projeto_id: int, session: Session = Depends(get_session)):
    session.delete(_projeto(session, projeto_id))
    session.commit()
    return {"ok": True}


# ---------------------------------------------------------------- documentos e análise


@app.post("/api/projetos/{projeto_id}/documentos")
async def enviar_documento(
    projeto_id: int, arquivo: UploadFile = File(...), tipo: str = Form("edital"), session: Session = Depends(get_session)
):
    p = _projeto(session, projeto_id)
    nome = os.path.basename(arquivo.filename or "documento")
    ext = nome.lower().rsplit(".", 1)[-1] if "." in nome else ""
    if ext not in {"pdf", "xlsx", "xlsm", "xls", "csv"}:
        raise HTTPException(400, "Formatos aceitos: PDF, XLSX, XLS e CSV.")
    conteudo = await arquivo.read()
    destino = config.UPLOADS_DIR / str(p.id)
    destino.mkdir(parents=True, exist_ok=True)
    caminho = destino / f"{uuid.uuid4().hex}.{ext}"
    caminho.write_bytes(conteudo)
    paginas, texto = 0, ""
    try:
        if ext == "pdf":
            paginas, texto = ler_pdf(conteudo)
        else:
            texto = planilha_para_texto(conteudo, nome)
    except Exception as e:
        caminho.unlink(missing_ok=True)
        raise HTTPException(400, f"Não foi possível ler o arquivo: {e}")
    doc = Documento(projeto_id=p.id, nome=nome, tipo=tipo, caminho=str(caminho), paginas=paginas, texto=texto)
    session.add(doc)
    session.commit()
    return {"id": doc.id, "nome": doc.nome, "tipo": doc.tipo, "paginas": paginas, "caracteres": len(texto)}


@app.delete("/api/documentos/{doc_id}")
def remover_documento(doc_id: int, session: Session = Depends(get_session)):
    doc = session.get(Documento, doc_id)
    if not doc:
        raise HTTPException(404, "Documento não encontrado.")
    try:
        os.remove(doc.caminho)
    except OSError:
        pass
    session.delete(doc)
    session.commit()
    return {"ok": True}


class AnaliseIn(BaseModel):
    contexto: str = ""
    substituir_itens: bool = True


@app.post("/api/projetos/{projeto_id}/analisar")
def analisar(projeto_id: int, dados: AnaliseIn, session: Session = Depends(get_session)):
    p = _projeto(session, projeto_id)
    if not p.documentos:
        raise HTTPException(400, "Envie ao menos um documento antes de analisar.")
    entradas = []
    for d in p.documentos:
        if d.caminho.lower().endswith(".pdf"):
            with open(d.caminho, "rb") as f:
                entradas.append(ia.DocumentoEntrada(nome=d.nome, tipo=d.tipo, conteudo=f.read(), texto=d.texto))
        else:
            entradas.append(ia.DocumentoEntrada(nome=d.nome, tipo=d.tipo, texto=d.texto))
    contexto = dados.contexto
    contexto += f"\nUF: {p.uf}. Data-base desejada: {p.data_base or 'não definida'}. Regime: {'desonerado' if p.desonerado else 'não desonerado'}."
    try:
        analise = ia.analisar_documentos(entradas, contexto)
    except ia.ErroIA as e:
        raise HTTPException(502, str(e))

    p.analise = analise
    if dados.substituir_itens:
        for it in [i for i in p.itens if not i.confirmado]:
            session.delete(it)
        session.flush()
    base_ordem = max((i.ordem for i in p.itens), default=0)
    for n, it in enumerate(analise.get("itens", []), start=1):
        alertas = ["Serviço não previsto no edital (omissão identificada pela análise)."] if it.get("omissao_do_edital") else []
        session.add(
            ItemOrcamento(
                projeto_id=p.id, ordem=base_ordem + n, item=it.get("item", ""), descricao=it.get("descricao", ""),
                unidade=normalizar_unidade(it.get("unidade", "")), quantidade=it.get("quantidade") or 0,
                disciplina=it.get("disciplina", ""), origem_quantidade=it.get("origem_quantidade", ""),
                fonte_edital=(it.get("fonte_referencia") or "").upper(), codigo_edital=it.get("codigo_referencia") or "",
                preco_edital=it.get("preco_unitario_edital"), alertas=alertas,
            )
        )
    escopo = analise.get("escopo") or {}
    if escopo.get("tipo_obra") in FAIXAS_BDI_TCU:
        p.bdi = {**(p.bdi or BDI_PADRAO), "tipo_obra": escopo["tipo_obra"]}
    if escopo.get("orgao") and not p.orgao:
        p.orgao = escopo["orgao"]
    session.commit()
    session.refresh(p)
    return _projeto_dict(p, completo=True)


# ---------------------------------------------------------------- itens


def _cel(row, col) -> str:
    """Texto de uma célula, tratando vazio/NaN do pandas."""
    if not col:
        return ""
    v = row.get(col)
    if v is None or (isinstance(v, float) and v != v):
        return ""
    return str(v).strip()


def _achar_col(colunas: list[str], *chaves: str) -> Optional[str]:
    for c in colunas:
        n = sem_acentos(c).lower()
        if any(n.startswith(k) or k in n for k in chaves):
            return c
    return None


@app.post("/api/projetos/{projeto_id}/itens/importar")
async def importar_itens(projeto_id: int, arquivo: UploadFile = File(...), session: Session = Depends(get_session)):
    """Importa a planilha orçamentária do edital diretamente, sem IA."""
    p = _projeto(session, projeto_id)
    conteudo = await arquivo.read()
    nome = (arquivo.filename or "").lower()
    if nome.endswith((".xlsx", ".xlsm", ".xls")):
        df = pd.read_excel(io.BytesIO(conteudo), header=None, dtype=object)
    else:
        df = pd.read_csv(io.BytesIO(conteudo), header=None, dtype=object, sep=None, engine="python")
    cab_idx = None
    for i in range(min(40, len(df))):
        cel = [sem_acentos(str(v)).lower() for v in df.iloc[i].tolist()]
        if any("descri" in c or "discrimina" in c for c in cel) and any(c.startswith("quant") or c == "qtd" or c == "qtde" for c in cel):
            cab_idx = i
            break
    if cab_idx is None:
        raise HTTPException(400, "Cabeçalho não encontrado (são necessárias colunas de descrição e quantidade).")
    cols = [str(v).strip() if str(v) != "nan" else f"col{j}" for j, v in enumerate(df.iloc[cab_idx])]
    dados = df.iloc[cab_idx + 1 :].copy()
    dados.columns = cols
    c_item = _achar_col(cols, "item")
    c_fonte = _achar_col(cols, "fonte", "banco", "base")
    c_cod = _achar_col(cols, "codigo", "cod")
    c_desc = _achar_col(cols, "descri", "discrimina")
    c_un = _achar_col(cols, "unid", "und")
    c_qtd = _achar_col(cols, "quant", "qtd", "qtde")
    c_preco = _achar_col(cols, "preco unit", "custo unit", "valor unit", "unitario")
    ordem = max((i.ordem for i in p.itens), default=0)
    n = 0
    grupo = ""
    for _, row in dados.iterrows():
        desc = _cel(row, c_desc)
        qtd = parse_numero_br(row.get(c_qtd)) if c_qtd else None
        if not desc:
            continue
        if qtd is None:
            grupo = desc.capitalize()  # linha de título de grupo vira a disciplina dos itens abaixo
            continue
        ordem += 1
        n += 1
        cod = _cel(row, c_cod)
        fonte = _cel(row, c_fonte).upper()
        m = re.match(r"^(SINAPI|SICRO|EMOP|SCO)\D*(\S+)$", cod.upper())
        if m and not fonte:
            fonte, cod = m.group(1), m.group(2)
        session.add(
            ItemOrcamento(
                projeto_id=p.id, ordem=ordem, item=_cel(row, c_item), descricao=desc,
                unidade=normalizar_unidade(_cel(row, c_un)), quantidade=qtd, disciplina=grupo,
                origem_quantidade="Planilha do edital", fonte_edital=fonte, codigo_edital=cod.removesuffix(".0"),
                preco_edital=parse_numero_br(row.get(c_preco)) if c_preco else None,
            )
        )
    session.commit()
    return {"importados": n}


class ItemIn(BaseModel):
    item: str = ""
    descricao: str
    unidade: str = ""
    quantidade: float = 0
    disciplina: str = ""
    origem_quantidade: str = ""
    custo_unitario: Optional[float] = None


class ItemPatch(BaseModel):
    item: Optional[str] = None
    descricao: Optional[str] = None
    unidade: Optional[str] = None
    quantidade: Optional[float] = None
    disciplina: Optional[str] = None
    origem_quantidade: Optional[str] = None
    custo_unitario: Optional[float] = None
    fonte: Optional[str] = None
    codigo: Optional[str] = None
    descricao_referencia: Optional[str] = None
    metodo_preco: Optional[str] = None
    confirmado: Optional[bool] = None


@app.get("/api/projetos/{projeto_id}/itens")
def listar_itens(projeto_id: int, session: Session = Depends(get_session)):
    return [_item_dict(i) for i in _projeto(session, projeto_id).itens]


@app.post("/api/projetos/{projeto_id}/itens")
def criar_item(projeto_id: int, dados: ItemIn, session: Session = Depends(get_session)):
    p = _projeto(session, projeto_id)
    it = ItemOrcamento(projeto_id=p.id, ordem=max((i.ordem for i in p.itens), default=0) + 1, **dados.model_dump())
    it.unidade = normalizar_unidade(it.unidade)
    if it.custo_unitario is not None:
        it.metodo_preco, it.confianca, it.confirmado = "manual", 1.0, True
    session.add(it)
    session.commit()
    return _item_dict(it)


@app.patch("/api/itens/{item_id}")
def editar_item(item_id: int, dados: ItemPatch, session: Session = Depends(get_session)):
    it = session.get(ItemOrcamento, item_id)
    if not it:
        raise HTTPException(404, "Item não encontrado.")
    mudancas = dados.model_dump(exclude_unset=True)
    for k, v in mudancas.items():
        setattr(it, k, v)
    if "custo_unitario" in mudancas and "metodo_preco" not in mudancas:
        it.metodo_preco, it.confianca = "manual", 1.0
    session.commit()
    return _item_dict(it)


@app.delete("/api/itens/{item_id}")
def remover_item(item_id: int, session: Session = Depends(get_session)):
    it = session.get(ItemOrcamento, item_id)
    if not it:
        raise HTTPException(404, "Item não encontrado.")
    session.delete(it)
    session.commit()
    return {"ok": True}


# ---------------------------------------------------------------- precificação, BDI e orçamento


@app.post("/api/projetos/{projeto_id}/precificar")
def precificar(projeto_id: int, refazer_confirmados: bool = False, session: Session = Depends(get_session)):
    p = _projeto(session, projeto_id)
    return precificar_projeto(session, p, refazer_confirmados)


@app.get("/api/projetos/{projeto_id}/bdi")
def obter_bdi(projeto_id: int, session: Session = Depends(get_session)):
    p = _projeto(session, projeto_id)
    return {**calcular_bdi(p.bdi or BDI_PADRAO), "faixas_tcu": FAIXAS_BDI_TCU}


@app.put("/api/projetos/{projeto_id}/bdi")
def salvar_bdi(projeto_id: int, parametros: dict, session: Session = Depends(get_session)):
    p = _projeto(session, projeto_id)
    try:
        resultado = calcular_bdi(parametros)
    except ValueError as e:
        raise HTTPException(400, str(e))
    p.bdi = {**BDI_PADRAO, **parametros}
    session.commit()
    return resultado


def _montar_orcamento(p: Projeto) -> tuple[dict, dict, list[dict]]:
    bdi = calcular_bdi(p.bdi or BDI_PADRAO)
    itens = []
    for i in p.itens:
        d = _item_dict(i)
        cand = next((c for c in d["candidatos"] if c.get("codigo") == i.codigo and c.get("fonte") == i.fonte), None)
        d["unidade_referencia"] = cand.get("unidade") if cand else ""
        itens.append(d)
    resumo = resumo_orcamento(itens, bdi["bdi"])
    alertas = auditar_itens(itens, resumo["curva_abc"])
    return resumo, bdi, alertas


@app.get("/api/projetos/{projeto_id}/orcamento")
def orcamento(projeto_id: int, session: Session = Depends(get_session)):
    p = _projeto(session, projeto_id)
    resumo, bdi, alertas = _montar_orcamento(p)
    return {**resumo, "projeto": _projeto_dict(p), "bdi": bdi, "alertas": alertas}


@app.get("/api/projetos/{projeto_id}/exportar.xlsx")
def exportar(projeto_id: int, session: Session = Depends(get_session)):
    p = _projeto(session, projeto_id)
    resumo, bdi, alertas = _montar_orcamento(p)
    dados = gerar_xlsx(_projeto_dict(p, completo=True), resumo, bdi, alertas)
    nome = re.sub(r"[^A-Za-z0-9_-]+", "_", sem_acentos(p.nome))[:60] or "orcamento"
    return StreamingResponse(
        io.BytesIO(dados),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{nome}.xlsx"'},
    )


# ---------------------------------------------------------------- frontend

if config.FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=config.FRONTEND_DIR), name="static")

    @app.get("/")
    def index():
        return FileResponse(config.FRONTEND_DIR / "index.html")

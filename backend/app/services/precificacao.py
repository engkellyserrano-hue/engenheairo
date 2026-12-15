"""Precifica os itens do orçamento usando as bases de referência e o histórico.

Ordem de decisão para cada item (do mais confiável ao menos):
1. Código informado no edital encontrado na base (fonte + código).
2. Composição mais parecida das fontes prioritárias (similaridade >= limiar).
3. Estimativa por orçamentos antigos (kNN), marcada para conferência.
4. Sem preço: vai para cotação/composição própria.
Itens já confirmados pelo usuário não são alterados.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import ItemOrcamento, OrcamentoHistorico, PrecoReferencia, Projeto
from .ml import EstimadorHistorico, IndiceReferencia

LIMIAR_SIMILARIDADE = 0.45  # abaixo disso a sugestão vira só candidato

_cache: dict[str, object] = {}


def invalidar_cache() -> None:
    _cache.clear()


def _indice(session: Session, uf: str) -> IndiceReferencia:
    chave = f"ref:{uf}"
    if chave not in _cache:
        refs = session.scalars(select(PrecoReferencia).where(PrecoReferencia.uf == uf)).all()
        _cache[chave] = IndiceReferencia(
            [
                {
                    "id": r.id, "fonte": r.fonte, "codigo": r.codigo, "descricao": r.descricao, "unidade": r.unidade,
                    "preco_desonerado": r.preco_desonerado, "preco_nao_desonerado": r.preco_nao_desonerado,
                }
                for r in refs
            ]
        )
    return _cache[chave]  # type: ignore[return-value]


def _estimador(session: Session) -> EstimadorHistorico:
    if "hist" not in _cache:
        linhas = session.scalars(select(OrcamentoHistorico)).all()
        _cache["hist"] = EstimadorHistorico(
            [{"descricao": h.descricao, "unidade": h.unidade, "custo_unitario": h.custo_unitario, "origem": h.origem} for h in linhas]
        )
    return _cache["hist"]  # type: ignore[return-value]


def precificar_projeto(session: Session, projeto: Projeto, refazer_confirmados: bool = False) -> dict:
    indice = _indice(session, projeto.uf)
    estimador = _estimador(session)
    contagem = {"codigo": 0, "similaridade": 0, "historico": 0, "sem_preco": 0, "mantidos": 0}

    for item in projeto.itens:
        if item.confirmado and not refazer_confirmados:
            contagem["mantidos"] += 1
            continue
        candidatos = indice.buscar(
            item.descricao, item.unidade, projeto.fontes_prioritarias, projeto.desonerado, k=5
        )
        item.candidatos = [c.to_dict() for c in candidatos]
        item.alertas = []

        ref = indice.por_codigo(item.fonte_edital, item.codigo_edital) if item.codigo_edital else None
        if ref:
            preco = IndiceReferencia._preco(ref, projeto.desonerado)
            _aplicar(item, ref["fonte"], ref["codigo"], ref["descricao"], preco, "codigo", 1.0)
            if ref["unidade"] and item.unidade and ref["unidade"] != item.unidade:
                item.alertas.append(f"Unidade da referência ({ref['unidade']}) difere da do item ({item.unidade}).")
            contagem["codigo"] += 1
            continue
        if item.codigo_edital:
            item.alertas.append(
                f"Código {item.fonte_edital} {item.codigo_edital} do edital não encontrado nas bases importadas "
                f"(importe a base/data-base correta)."
            )

        melhor = candidatos[0] if candidatos else None
        if melhor and melhor.score >= LIMIAR_SIMILARIDADE and melhor.preco is not None:
            _aplicar(item, melhor.fonte, melhor.codigo, melhor.descricao, melhor.preco, "similaridade", melhor.score)
            if "unidade diferente" in melhor.motivo or "divergentes" in melhor.motivo:
                item.alertas.append(f"Conferir composição sugerida: {melhor.motivo}.")
            contagem["similaridade"] += 1
            continue

        est = estimador.estimar(item.descricao, item.unidade) if estimador.treinado else None
        if est:
            _aplicar(item, "HISTORICO", "", f"Estimativa por {len(est.vizinhos)} itens de orçamentos anteriores", est.valor, "historico", est.confianca)
            item.alertas.append(
                f"Preço estimado por histórico (faixa {_brl(est.minimo)} a {_brl(est.maximo)}); confirmar com composição ou cotação."
            )
            item.candidatos = item.candidatos + [{"fonte": "HISTORICO", "vizinhos": est.vizinhos}]
            contagem["historico"] += 1
            continue

        _aplicar(item, "", "", "", None, "", 0.0)
        item.alertas.append("Sem referência: elaborar composição própria ou cotar.")
        contagem["sem_preco"] += 1

    session.commit()
    return contagem


def _brl(v: float) -> str:
    return "R$ " + f"{v:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def _aplicar(item: ItemOrcamento, fonte, codigo, desc_ref, preco, metodo, confianca) -> None:
    item.fonte = fonte
    item.codigo = str(codigo)
    item.descricao_referencia = desc_ref
    item.custo_unitario = round(preco, 2) if preco is not None else None
    item.metodo_preco = metodo
    item.confianca = round(float(confianca), 3)

"""BDI, totais, curva ABC e auditoria do orçamento."""
from __future__ import annotations

from collections import defaultdict

from .texto import normalizar_descricao, unidades_compativeis

# Faixas de referência do Acórdão TCU 2622/2013 (1º quartil, médio, 3º quartil), em %.
# Conferir sempre com o edital: o órgão pode fixar outro BDI ou exigir composição própria.
FAIXAS_BDI_TCU = {
    "edificacoes": {
        "nome": "Construção de edifícios",
        "AC": (3.00, 4.00, 5.50), "SG": (0.80, 0.80, 1.00), "R": (0.97, 1.27, 1.27),
        "DF": (0.59, 1.23, 1.39), "L": (6.16, 7.40, 8.96), "BDI": (20.34, 22.12, 25.00),
    },
    "rodovias": {
        "nome": "Construção de rodovias e ferrovias",
        "AC": (3.80, 4.01, 4.67), "SG": (0.32, 0.40, 0.74), "R": (0.50, 0.56, 0.97),
        "DF": (1.02, 1.11, 1.21), "L": (6.64, 7.30, 8.69), "BDI": (19.60, 20.97, 24.23),
    },
    "saneamento": {
        "nome": "Redes de abastecimento de água, coleta de esgoto e correlatas",
        "AC": (3.43, 4.93, 6.71), "SG": (0.28, 0.49, 0.75), "R": (1.00, 1.39, 1.74),
        "DF": (0.94, 0.99, 1.17), "L": (6.74, 8.04, 9.40), "BDI": (20.76, 24.18, 26.44),
    },
    "portuarias": {
        "nome": "Obras portuárias, marítimas e fluviais",
        "AC": (4.00, 5.52, 7.85), "SG": (0.81, 1.22, 1.99), "R": (1.46, 2.32, 3.16),
        "DF": (0.94, 1.02, 1.33), "L": (7.14, 8.40, 10.43), "BDI": (22.80, 25.52, 30.95),
    },
    "fornecimento": {
        "nome": "Fornecimento de materiais e equipamentos",
        "AC": (1.50, 3.45, 4.49), "SG": (0.30, 0.48, 0.82), "R": (0.56, 0.85, 0.89),
        "DF": (0.85, 0.85, 1.11), "L": (3.50, 5.11, 6.22), "BDI": (11.10, 14.02, 16.80),
    },
}

BDI_PADRAO = {
    "tipo_obra": "edificacoes",
    "AC": 4.00,  # administração central
    "S": 0.40,  # seguro
    "G": 0.40,  # garantia
    "R": 1.27,  # risco
    "DF": 1.23,  # despesas financeiras
    "L": 7.40,  # lucro
    "PIS": 0.65,
    "COFINS": 3.00,
    "ISS": 2.50,  # alíquota municipal x parcela de mão de obra; conferir no município da obra
    "CPRB": 0.0,  # contribuição previdenciária sobre receita bruta (só no regime desonerado)
}


def calcular_bdi(p: dict) -> dict:
    """Fórmula do TCU: BDI = [(1+AC+S+R+G)(1+DF)(1+L) / (1-I)] - 1."""
    v = {k: float(p.get(k, BDI_PADRAO.get(k, 0)) or 0) / 100 for k in ("AC", "S", "G", "R", "DF", "L", "PIS", "COFINS", "ISS", "CPRB")}
    tributos = v["PIS"] + v["COFINS"] + v["ISS"] + v["CPRB"]
    if tributos >= 1:
        raise ValueError("Soma de tributos inválida.")
    bdi = ((1 + v["AC"] + v["S"] + v["R"] + v["G"]) * (1 + v["DF"]) * (1 + v["L"]) / (1 - tributos)) - 1
    bdi_pct = round(bdi * 100, 2)

    tipo = p.get("tipo_obra", "edificacoes")
    faixa = FAIXAS_BDI_TCU.get(tipo)
    alertas = []
    if faixa:
        comparar = {
            "AC": v["AC"] * 100, "SG": (v["S"] + v["G"]) * 100, "R": v["R"] * 100,
            "DF": v["DF"] * 100, "L": v["L"] * 100,
        }
        for k, valor in comparar.items():
            lo, _, hi = faixa[k]
            if valor < lo - 1e-9 or valor > hi + 1e-9:
                alertas.append(f"{k} = {valor:.2f}% fora da faixa TCU ({lo:.2f}% a {hi:.2f}%) para {faixa['nome']}.")
        # Faixa do BDI total no acórdão não inclui CPRB
        bdi_sem_cprb = (
            ((1 + v["AC"] + v["S"] + v["R"] + v["G"]) * (1 + v["DF"]) * (1 + v["L"]) / (1 - (tributos - v["CPRB"]))) - 1
        ) * 100
        lo, _, hi = faixa["BDI"]
        if bdi_sem_cprb < lo or bdi_sem_cprb > hi:
            alertas.append(f"BDI (sem CPRB) = {bdi_sem_cprb:.2f}% fora da faixa TCU ({lo:.2f}% a {hi:.2f}%).")
    if v["CPRB"] > 0:
        alertas.append(
            "CPRB incluída: confira a alíquota vigente na data-base (regra de transição da Lei 14.973/2024)."
        )
    return {"bdi": bdi_pct, "tributos": round(tributos * 100, 2), "parametros": {**BDI_PADRAO, **p}, "alertas": alertas}


def resumo_orcamento(itens: list[dict], bdi_pct: float) -> dict:
    """Totais, curva ABC e agrupamento por disciplina."""
    linhas = []
    for it in itens:
        custo = it.get("custo_unitario")
        qtd = it.get("quantidade") or 0
        custo_total = round((custo or 0) * qtd, 2)
        preco_unit = round((custo or 0) * (1 + bdi_pct / 100), 2)
        linhas.append({**it, "custo_total": custo_total, "preco_unitario": preco_unit, "preco_total": round(preco_unit * qtd, 2)})

    total_custo = round(sum(l["custo_total"] for l in linhas), 2)
    total_preco = round(sum(l["preco_total"] for l in linhas), 2)

    # Curva ABC: A até 80% do valor, B até 95%, C o resto
    ordenadas = sorted(linhas, key=lambda l: l["custo_total"], reverse=True)
    acumulado = 0.0
    curva = []
    for l in ordenadas:
        if total_custo <= 0:
            break
        # Classe pelo acumulado antes do item: o item que cruza 80% ainda é A
        pct_antes = acumulado / total_custo * 100
        acumulado += l["custo_total"]
        pct_acum = acumulado / total_custo * 100
        classe = "A" if pct_antes < 80 else ("B" if pct_antes < 95 else "C")
        curva.append(
            {
                "id": l.get("id"), "item": l.get("item"), "descricao": l["descricao"], "custo_total": l["custo_total"],
                "percentual": round(l["custo_total"] / total_custo * 100, 2), "acumulado": round(pct_acum, 2), "classe": classe,
            }
        )
    por_disciplina: dict[str, float] = defaultdict(float)
    for l in linhas:
        por_disciplina[l.get("disciplina") or "Sem disciplina"] += l["preco_total"]

    sem_preco = [l for l in linhas if l.get("custo_unitario") is None]
    return {
        "linhas": linhas,
        "total_custo": total_custo,
        "total_preco": total_preco,
        "bdi": bdi_pct,
        "curva_abc": curva,
        "por_disciplina": {k: round(v, 2) for k, v in sorted(por_disciplina.items(), key=lambda kv: -kv[1])},
        "itens_sem_preco": len(sem_preco),
    }


def auditar_itens(itens: list[dict], curva_abc: list[dict] | None = None) -> list[dict]:
    """Regras de auditoria sobre as linhas do orçamento.

    Retorna alertas com nível (baixo, medio, alto, critico) e ação sugerida.
    """
    classe = {c["id"]: c["classe"] for c in (curva_abc or [])}
    alertas: list[dict] = []
    vistos: dict[tuple, list] = defaultdict(list)

    for it in itens:
        iid = it.get("id")
        rotulo = f"Item {it.get('item') or iid}"
        if not it.get("quantidade"):
            alertas.append(_alerta(iid, "medio", f"{rotulo}: quantidade zerada ou ausente.", "Revisar quantitativo"))
        if it.get("custo_unitario") is None:
            alertas.append(_alerta(iid, "alto", f"{rotulo}: sem custo unitário de referência.", "Compor custo ou cotar"))
        if it.get("unidade_referencia") and not unidades_compativeis(it.get("unidade", ""), it["unidade_referencia"]):
            alertas.append(
                _alerta(
                    iid, "alto",
                    f"{rotulo}: unidade do item ({it.get('unidade')}) diferente da referência ({it['unidade_referencia']}).",
                    "Revisar composição/conversão de unidade",
                )
            )
        if it.get("metodo_preco") == "historico" and (it.get("confianca") or 0) < 0.35:
            alertas.append(_alerta(iid, "medio", f"{rotulo}: preço estimado por histórico com baixa confiança.", "Cotar contingência"))
        pe, cu = it.get("preco_edital"), it.get("custo_unitario")
        if pe and cu:
            desvio = (pe - cu) / cu * 100
            em_a = classe.get(iid) == "A"
            if desvio > 25:
                nivel = "critico" if em_a else "alto"
                alertas.append(
                    _alerta(iid, nivel, f"{rotulo}: preço do edital {desvio:.0f}% acima da referência"
                            + (" (curva A — possível sobrepreço/jogo de planilha)." if em_a else "."), "Verificar sobrepreço")
                )
            elif desvio < -25:
                nivel = "alto" if em_a else "medio"
                alertas.append(
                    _alerta(iid, nivel, f"{rotulo}: preço do edital {abs(desvio):.0f}% abaixo da referência"
                            + " (risco de subdimensionamento/inexequibilidade).", "Revisar composição e produtividade")
                )
        chave = (normalizar_descricao(it.get("descricao", "")), (it.get("unidade") or "").lower())
        vistos[chave].append(it)

    for (_, _), grupo in vistos.items():
        if len(grupo) > 1:
            nums = ", ".join(str(g.get("item") or g.get("id")) for g in grupo)
            alertas.append(_alerta(grupo[0].get("id"), "medio", f"Possível duplicidade entre os itens {nums}.", "Verificar duplicidade"))
    return alertas


def _alerta(item_id, nivel: str, mensagem: str, acao: str) -> dict:
    return {"item_id": item_id, "nivel": nivel, "mensagem": mensagem, "acao": acao}

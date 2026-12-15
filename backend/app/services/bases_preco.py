"""Importação de bases de preço (SINAPI, SICRO, EMOP, SCO-Rio, prefeituras, base própria).

Cada órgão publica as planilhas num layout diferente e o layout muda entre
meses. Em vez de um parser por fonte, o importador procura a linha de
cabeçalho e reconhece as colunas pelo nome. Quando o reconhecimento falhar,
o usuário pode informar o mapeamento de colunas explicitamente.
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field

import pandas as pd

from .texto import normalizar_unidade, parse_numero_br, sem_acentos

FONTES_CONHECIDAS = {
    "SINAPI": "SINAPI (Caixa/IBGE)",
    "SICRO": "SICRO (DNIT)",
    "EMOP": "EMOP-RJ",
    "SCO": "SCO-Rio (Prefeitura do Rio)",
    "PREFEITURA": "Tabela de prefeitura",
    "PROPRIA": "Base própria",
    "COTACAO": "Cotação de mercado",
}

# Palavras-chave para reconhecer cada coluna (já sem acento e em minúsculas).
PADROES_COLUNA = {
    "codigo": ["codigo", "cod.", "cod", "item"],
    "descricao": ["descricao", "discriminacao", "especificacao", "servico"],
    "unidade": ["unidade", "unid", "und", "un"],
    "preco_nao_desonerado": ["nao desonerado", "sem desoneracao", "s/ desoneracao"],
    "preco_desonerado": ["desonerado", "com desoneracao", "c/ desoneracao"],
    "preco": ["custo total", "preco unitario", "custo unitario", "preco", "custo", "valor", "total"],
}


@dataclass
class ResultadoImportacao:
    linhas: list[dict]
    mapeamento: dict[str, str]
    ignoradas: int = 0
    avisos: list[str] = field(default_factory=list)


def _ler_tabela(conteudo: bytes, nome_arquivo: str) -> pd.DataFrame:
    nome = nome_arquivo.lower()
    if nome.endswith((".xlsx", ".xlsm", ".xls")):
        return pd.read_excel(io.BytesIO(conteudo), header=None, dtype=object)
    for enc in ("utf-8-sig", "latin-1"):
        for sep in (";", ",", "\t"):
            try:
                df = pd.read_csv(io.BytesIO(conteudo), header=None, dtype=object, sep=sep, encoding=enc)
            except (UnicodeDecodeError, pd.errors.ParserError):
                continue
            if df.shape[1] >= 3:
                return df
    raise ValueError("Não foi possível ler o arquivo. Use CSV (separado por ; ou ,) ou XLSX.")


def _norm(valor) -> str:
    return sem_acentos(str(valor or "")).strip().lower()


def _achar_cabecalho(df: pd.DataFrame, limite: int = 40) -> int:
    for i in range(min(limite, len(df))):
        celulas = [_norm(v) for v in df.iloc[i].tolist()]
        tem_cod = any(c.startswith("cod") for c in celulas)
        tem_desc = any("descri" in c or "discrimina" in c for c in celulas)
        if tem_cod and tem_desc:
            return i
    raise ValueError("Cabeçalho não encontrado: a planilha precisa de colunas de código e descrição.")


def _mapear_colunas(cabecalho: list[str]) -> dict[str, str]:
    mapeamento: dict[str, str] = {}
    usadas: set[str] = set()
    # A ordem importa: "nao desonerado" antes de "desonerado", e preço genérico por último.
    for campo in ["codigo", "descricao", "unidade", "preco_nao_desonerado", "preco_desonerado", "preco"]:
        for padrao in PADROES_COLUNA[campo]:
            for col in cabecalho:
                if col in usadas or not col:
                    continue
                n = _norm(col)
                if campo == "unidade" and n not in PADROES_COLUNA["unidade"] and not n.startswith("unid"):
                    continue
                if campo == "codigo" and not (n.startswith("cod") or n == "item"):
                    continue
                if campo == "preco_desonerado" and "nao" in n:
                    continue
                if padrao in n:
                    mapeamento[campo] = col
                    usadas.add(col)
                    break
            if campo in mapeamento:
                break
    return mapeamento


def importar_planilha(
    conteudo: bytes,
    nome_arquivo: str,
    regime_preco_unico: str = "nao_desonerado",
    mapeamento_manual: dict[str, str] | None = None,
) -> ResultadoImportacao:
    """Lê uma planilha de base de preços e devolve linhas no formato unificado.

    regime_preco_unico: quando o arquivo tem só uma coluna de preço, indica se ela é
    "desonerado" ou "nao_desonerado" (a SINAPI publica um arquivo para cada regime).
    """
    df = _ler_tabela(conteudo, nome_arquivo)
    linha_cab = _achar_cabecalho(df)
    cabecalho = [str(v).strip() if v is not None and str(v) != "nan" else "" for v in df.iloc[linha_cab].tolist()]
    # Garante nomes únicos
    vistos: dict[str, int] = {}
    for i, c in enumerate(cabecalho):
        if c in vistos:
            vistos[c] += 1
            cabecalho[i] = f"{c}_{vistos[c]}"
        else:
            vistos[c] = 0
    dados = df.iloc[linha_cab + 1 :].copy()
    dados.columns = cabecalho

    mapeamento = mapeamento_manual or _mapear_colunas(cabecalho)
    faltando = [c for c in ("codigo", "descricao", "unidade") if c not in mapeamento]
    if faltando:
        raise ValueError(f"Colunas não reconhecidas: {', '.join(faltando)}. Colunas encontradas: {cabecalho}")
    if not any(k in mapeamento for k in ("preco", "preco_desonerado", "preco_nao_desonerado")):
        raise ValueError(f"Nenhuma coluna de preço reconhecida. Colunas encontradas: {cabecalho}")

    linhas: list[dict] = []
    ignoradas = 0
    for _, row in dados.iterrows():
        codigo = str(row.get(mapeamento["codigo"]) or "").strip()
        descricao = str(row.get(mapeamento["descricao"]) or "").strip()
        unidade = str(row.get(mapeamento["unidade"]) or "").strip()
        if not codigo or codigo == "nan" or not descricao or descricao == "nan":
            ignoradas += 1
            continue
        if codigo.endswith(".0"):
            codigo = codigo[:-2]
        p_des = parse_numero_br(row.get(mapeamento["preco_desonerado"])) if "preco_desonerado" in mapeamento else None
        p_nao = (
            parse_numero_br(row.get(mapeamento["preco_nao_desonerado"])) if "preco_nao_desonerado" in mapeamento else None
        )
        if "preco" in mapeamento:
            p = parse_numero_br(row.get(mapeamento["preco"]))
            if regime_preco_unico == "desonerado" and p_des is None:
                p_des = p
            elif p_nao is None:
                p_nao = p
        if p_des is None and p_nao is None:
            ignoradas += 1  # linhas de título de grupo, sem preço
            continue
        linhas.append(
            {
                "codigo": codigo,
                "descricao": descricao,
                "unidade": normalizar_unidade(unidade) or unidade,
                "preco_desonerado": p_des,
                "preco_nao_desonerado": p_nao,
            }
        )

    avisos = []
    if not linhas:
        avisos.append("Nenhuma linha com preço foi encontrada.")
    return ResultadoImportacao(linhas=linhas, mapeamento=mapeamento, ignoradas=ignoradas, avisos=avisos)


def importar_historico(conteudo: bytes, nome_arquivo: str) -> list[dict]:
    """Lê um orçamento antigo (descrição, unidade, custo/preço unitário)."""
    df = _ler_tabela(conteudo, nome_arquivo)
    linha_cab = None
    for i in range(min(40, len(df))):
        celulas = [_norm(v) for v in df.iloc[i].tolist()]
        if any("descri" in c or "discrimina" in c for c in celulas) and any(
            ("unit" in c and ("preco" in c or "custo" in c or "valor" in c)) for c in celulas
        ):
            linha_cab = i
            break
    if linha_cab is None:
        raise ValueError("Cabeçalho não encontrado: são necessárias colunas de descrição e preço/custo unitário.")
    cab = [str(v).strip() if v is not None and str(v) != "nan" else f"col{i}" for i, v in enumerate(df.iloc[linha_cab])]
    dados = df.iloc[linha_cab + 1 :].copy()
    dados.columns = cab
    col_desc = next(c for c in cab if "descri" in _norm(c) or "discrimina" in _norm(c))
    col_unid = next((c for c in cab if _norm(c).startswith("un")), None)
    col_preco = next(
        c for c in cab if "unit" in _norm(c) and any(k in _norm(c) for k in ("preco", "custo", "valor"))
    )
    linhas = []
    for _, row in dados.iterrows():
        desc = str(row.get(col_desc) or "").strip()
        preco = parse_numero_br(row.get(col_preco))
        if not desc or desc == "nan" or preco is None or preco <= 0:
            continue
        linhas.append(
            {
                "descricao": desc,
                "unidade": normalizar_unidade(str(row.get(col_unid) or "")) if col_unid else "",
                "custo_unitario": preco,
            }
        )
    return linhas

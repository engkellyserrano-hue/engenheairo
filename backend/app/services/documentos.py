"""Leitura de documentos enviados (PDF e planilhas)."""
from __future__ import annotations

import io

import pandas as pd
from pypdf import PdfReader


def ler_pdf(conteudo: bytes) -> tuple[int, str]:
    """Retorna (número de páginas, texto extraído)."""
    leitor = PdfReader(io.BytesIO(conteudo))
    partes = []
    for i, pagina in enumerate(leitor.pages, start=1):
        try:
            texto = pagina.extract_text() or ""
        except Exception:  # PDFs escaneados/corrompidos: segue sem texto
            texto = ""
        partes.append(f"--- página {i} ---\n{texto}")
    return len(leitor.pages), "\n".join(partes)


def planilha_para_texto(conteudo: bytes, nome: str, max_linhas: int = 3000) -> str:
    """Converte planilha (XLSX/CSV) em texto tabular para a IA ler."""
    if nome.lower().endswith((".xlsx", ".xlsm", ".xls")):
        abas = pd.read_excel(io.BytesIO(conteudo), sheet_name=None, header=None, dtype=object)
    else:
        abas = {"planilha": pd.read_csv(io.BytesIO(conteudo), header=None, dtype=object, sep=None, engine="python")}
    saida = []
    for aba, df in abas.items():
        df = df.dropna(how="all").dropna(axis=1, how="all").head(max_linhas)
        saida.append(f"### Aba: {aba}")
        for _, row in df.iterrows():
            celulas = ["" if pd.isna(v) else str(v).strip() for v in row.tolist()]
            saida.append(" | ".join(celulas))
    return "\n".join(saida)

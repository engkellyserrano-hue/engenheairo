"""Exportação do orçamento para Excel (planilha sintética, curva ABC, BDI e análise)."""
from __future__ import annotations

import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

AZUL = PatternFill("solid", fgColor="1F3A5F")
CINZA = PatternFill("solid", fgColor="EEF2F6")
BRANCO = Font(color="FFFFFF", bold=True)
FINA = Side(style="thin", color="C8D0DA")
BORDA = Border(left=FINA, right=FINA, top=FINA, bottom=FINA)
MOEDA = '"R$" #,##0.00'


def _cabecalho(ws, linha: int, titulos: list[str], larguras: list[int]) -> None:
    for i, (t, w) in enumerate(zip(titulos, larguras), start=1):
        c = ws.cell(row=linha, column=i, value=t)
        c.fill, c.font, c.border = AZUL, BRANCO, BORDA
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(i)].width = w


def gerar_xlsx(projeto: dict, resumo: dict, bdi: dict, alertas: list[dict]) -> bytes:
    wb = Workbook()

    # --- Planilha orçamentária sintética ---
    ws = wb.active
    ws.title = "Orçamento"
    ws["A1"] = f"ORÇAMENTO — {projeto['nome']}"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = (
        f"Órgão: {projeto.get('orgao') or '-'}   UF: {projeto.get('uf')}   Data-base: {projeto.get('data_base') or '-'}   "
        f"Regime: {'desonerado' if projeto.get('desonerado') else 'não desonerado'}   BDI: {bdi['bdi']:.2f}%"
    )
    titulos = ["Item", "Fonte", "Código", "Descrição", "Und", "Quant.", "Custo unit.", "Preço unit. c/ BDI", "Preço total", "Método", "Confiança"]
    _cabecalho(ws, 4, titulos, [8, 10, 12, 60, 7, 12, 14, 16, 16, 12, 10])
    lin = 5
    linha_bdi = 5 + len(resumo["linhas"]) + 1  # linha onde o BDI fica, abaixo dos itens
    for l in resumo["linhas"]:
        valores = [
            l.get("item"), l.get("fonte"), l.get("codigo"), l.get("descricao"), l.get("unidade"), l.get("quantidade"),
            l.get("custo_unitario"), None, None, l.get("metodo_preco"), l.get("confianca"),
        ]
        for col, v in enumerate(valores, start=1):
            c = ws.cell(row=lin, column=col, value=v)
            c.border = BORDA
        # Fórmulas, para o orçamento continuar editável no Excel
        ws.cell(row=lin, column=8, value=f"=ROUND(G{lin}*(1+$B${linha_bdi}),2)")
        ws.cell(row=lin, column=9, value=f"=ROUND(F{lin}*H{lin},2)")
        for col in (7, 8, 9):
            ws.cell(row=lin, column=col).number_format = MOEDA
        ws.cell(row=lin, column=11).number_format = "0%"
        ws.cell(row=lin, column=4).alignment = Alignment(wrap_text=True, vertical="top")
        lin += 1
    ultima = lin - 1
    lin = linha_bdi
    ws.cell(row=lin, column=1, value="BDI").font = Font(bold=True)
    ws.cell(row=lin, column=2, value=bdi["bdi"] / 100).number_format = "0.00%"
    ws.cell(row=lin, column=8, value="TOTAL").font = Font(bold=True)
    tot = ws.cell(row=lin, column=9, value=f"=SUM(I5:I{max(ultima, 5)})")
    tot.number_format, tot.font = MOEDA, Font(bold=True)
    ws.freeze_panes = "A5"

    # --- Curva ABC ---
    ws2 = wb.create_sheet("Curva ABC")
    _cabecalho(ws2, 1, ["Classe", "Item", "Descrição", "Custo total", "%", "% acumulado"], [8, 8, 70, 16, 8, 12])
    for i, c in enumerate(resumo["curva_abc"], start=2):
        for col, v in enumerate([c["classe"], c["item"], c["descricao"], c["custo_total"], c["percentual"] / 100, c["acumulado"] / 100], start=1):
            cell = ws2.cell(row=i, column=col, value=v)
            cell.border = BORDA
            if c["classe"] == "A":
                cell.fill = CINZA
        ws2.cell(row=i, column=4).number_format = MOEDA
        ws2.cell(row=i, column=5).number_format = "0.00%"
        ws2.cell(row=i, column=6).number_format = "0.00%"

    # --- Composição do BDI ---
    ws3 = wb.create_sheet("BDI")
    _cabecalho(ws3, 1, ["Parcela", "%"], [40, 10])
    nomes = {
        "AC": "Administração central", "S": "Seguro", "G": "Garantia", "R": "Risco", "DF": "Despesas financeiras",
        "L": "Lucro", "PIS": "PIS", "COFINS": "COFINS", "ISS": "ISS", "CPRB": "CPRB",
    }
    r = 2
    for k, nome in nomes.items():
        ws3.cell(row=r, column=1, value=f"{nome} ({k})")
        ws3.cell(row=r, column=2, value=float(bdi["parametros"].get(k, 0)) / 100).number_format = "0.00%"
        r += 1
    ws3.cell(row=r + 1, column=1, value="BDI = [(1+AC+S+R+G)(1+DF)(1+L)/(1-I)] - 1").font = Font(italic=True)
    ws3.cell(row=r + 2, column=1, value="BDI calculado").font = Font(bold=True)
    ws3.cell(row=r + 2, column=2, value=bdi["bdi"] / 100).number_format = "0.00%"
    for i, a in enumerate(bdi.get("alertas", []), start=r + 4):
        ws3.cell(row=i, column=1, value=f"⚠ {a}")

    # --- Alertas de auditoria ---
    ws4 = wb.create_sheet("Auditoria")
    _cabecalho(ws4, 1, ["Nível", "Mensagem", "Ação sugerida"], [10, 90, 30])
    ordem = {"critico": 0, "alto": 1, "medio": 2, "baixo": 3}
    for i, a in enumerate(sorted(alertas, key=lambda a: ordem.get(a["nivel"], 9)), start=2):
        ws4.cell(row=i, column=1, value=a["nivel"])
        ws4.cell(row=i, column=2, value=a["mensagem"]).alignment = Alignment(wrap_text=True)
        ws4.cell(row=i, column=3, value=a["acao"])

    # --- Análise técnica da IA ---
    analise = projeto.get("analise")
    if analise:
        ws5 = wb.create_sheet("Análise técnica")
        ws5.column_dimensions["A"].width = 28
        ws5.column_dimensions["B"].width = 110
        r = 1

        def escrever(titulo, texto):
            nonlocal r
            ws5.cell(row=r, column=1, value=titulo).font = Font(bold=True)
            c = ws5.cell(row=r, column=2, value=texto)
            c.alignment = Alignment(wrap_text=True, vertical="top")
            r += 1

        escrever("Resumo executivo", analise.get("resumo_executivo", ""))
        for k, v in (analise.get("escopo") or {}).items():
            escrever(f"Escopo — {k}", ", ".join(map(str, v)) if isinstance(v, list) else ("" if v is None else str(v)))
        for p in analise.get("premissas", []):
            escrever("Premissa", p)
        for secao, nome in [
            ("divergencias", "Divergência"), ("omissoes", "Omissão"),
            ("riscos_tecnicos", "Risco técnico"), ("riscos_financeiros", "Risco financeiro"),
        ]:
            for p in analise.get(secao, []):
                escrever(f"{nome} [{p.get('nivel')}]", f"{p.get('titulo')}: {p.get('descricao')} | Impacto: {p.get('impacto')} | Ação: {p.get('acao')}")
        for p in analise.get("duvidas_rfi", []):
            escrever("Dúvida (RFI)", p)
        for p in analise.get("recomendacoes", []):
            escrever("Recomendação", p)
        escrever("Conclusão técnica", analise.get("conclusao", ""))

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

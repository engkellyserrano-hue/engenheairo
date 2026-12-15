"""Testes de ponta a ponta (sem chamar a IA) e dos módulos de cálculo."""
import os
import tempfile
from pathlib import Path

import pytest

_TMP = tempfile.mkdtemp()
os.environ["ENGENHEAIRO_DB"] = f"sqlite:///{_TMP}/teste.db"
os.environ["ENGENHEAIRO_UPLOADS"] = f"{_TMP}/uploads"

from fastapi.testclient import TestClient  # noqa: E402

from backend.app.main import app  # noqa: E402
from backend.app.services.ml import EstimadorHistorico, IndiceReferencia  # noqa: E402
from backend.app.services.orcamento import auditar_itens, calcular_bdi, resumo_orcamento  # noqa: E402
from backend.app.services.texto import normalizar_unidade, parse_numero_br  # noqa: E402

EXEMPLOS = Path(__file__).resolve().parents[2] / "data" / "exemplos"


def test_parse_numero_br():
    assert parse_numero_br("1.234,56") == 1234.56
    assert parse_numero_br("R$ 12,00") == 12.0
    assert parse_numero_br("12.5") == 12.5
    assert parse_numero_br("-") is None


def test_unidades():
    assert normalizar_unidade("M²") == "m2"
    assert normalizar_unidade("Und") == "un"
    assert normalizar_unidade("vb") == "vb"


def test_bdi_formula_tcu():
    # (1+0.04+0.004+0.004+0.0127)*(1+0.0123)*(1+0.074)/(1-0.0615) - 1
    r = calcular_bdi({"AC": 4, "S": 0.4, "G": 0.4, "R": 1.27, "DF": 1.23, "L": 7.4, "PIS": 0.65, "COFINS": 3, "ISS": 2.5, "CPRB": 0})
    esperado = ((1 + 0.04 + 0.004 + 0.004 + 0.0127) * 1.0123 * 1.074 / (1 - 0.0615) - 1) * 100
    assert r["bdi"] == pytest.approx(esperado, abs=0.01)
    assert not r["alertas"]


def test_bdi_alerta_fora_da_faixa():
    r = calcular_bdi({"AC": 10, "L": 15, "tipo_obra": "edificacoes"})
    assert any("AC" in a for a in r["alertas"])
    assert any("L =" in a for a in r["alertas"])


def test_indice_casa_descricao_parecida():
    refs = [
        {"id": 1, "fonte": "SINAPI", "codigo": "1", "descricao": "ALVENARIA DE VEDAÇÃO DE BLOCOS CERÂMICOS 9X19X19 CM", "unidade": "m2", "preco_desonerado": 60, "preco_nao_desonerado": 70},
        {"id": 2, "fonte": "SINAPI", "codigo": "2", "descricao": "CONCRETO FCK 25 MPA PREPARO EM BETONEIRA", "unidade": "m3", "preco_desonerado": 500, "preco_nao_desonerado": 520},
        {"id": 3, "fonte": "EMOP", "codigo": "3", "descricao": "ALVENARIA DE TIJOLO MACIÇO", "unidade": "m2", "preco_desonerado": None, "preco_nao_desonerado": 90},
    ]
    idx = IndiceReferencia(refs)
    c = idx.buscar("Alvenaria bloco cerâmico 9x19x19", "m2", desonerado=False)
    assert c[0].codigo == "1"
    assert c[0].preco == 70
    assert idx.buscar("Alvenaria bloco cerâmico 9x19x19", "m2", desonerado=True)[0].preco == 60
    assert idx.por_codigo("SINAPI", "2")["id"] == 2


def test_estimador_respeita_unidade():
    est = EstimadorHistorico(
        [
            {"descricao": "porta de madeira 80x210 completa", "unidade": "un", "custo_unitario": 1000},
            {"descricao": "porta de madeira 90x210 com ferragens", "unidade": "un", "custo_unitario": 1200},
            {"descricao": "porta de madeira por m2", "unidade": "m2", "custo_unitario": 50},
        ]
    )
    e = est.estimar("porta madeira 80x210", "un")
    assert e is not None
    assert 1000 <= e.valor <= 1200
    assert all(v["unidade"] == "un" for v in e.vizinhos)


def test_curva_abc_e_auditoria():
    itens = [
        {"id": 1, "item": "1", "descricao": "A", "unidade": "m2", "quantidade": 100, "custo_unitario": 100, "preco_edital": 150},
        {"id": 2, "item": "2", "descricao": "B", "unidade": "m2", "quantidade": 10, "custo_unitario": 10},
        {"id": 3, "item": "3", "descricao": "B", "unidade": "m2", "quantidade": 0, "custo_unitario": None},
    ]
    r = resumo_orcamento(itens, 25.0)
    assert r["total_custo"] == 10100
    assert r["linhas"][0]["preco_unitario"] == 125.0
    assert r["curva_abc"][0]["classe"] == "A"
    alertas = auditar_itens(itens, r["curva_abc"])
    niveis = {(a["item_id"], a["nivel"]) for a in alertas}
    assert (1, "critico") in niveis  # 50% acima da referência na curva A
    assert any("duplicidade" in a["mensagem"] for a in alertas)
    assert any(a["item_id"] == 3 and "sem custo" in a["mensagem"] for a in alertas)


def test_fluxo_completo_sem_ia():
    with TestClient(app) as cli:
        with open(EXEMPLOS / "base_exemplo_sinapi.csv", "rb") as f:
            r = cli.post("/api/bases/importar", files={"arquivo": ("sinapi.csv", f)}, data={"fonte": "SINAPI", "data_base": "2026-10"})
        assert r.status_code == 200, r.text
        assert r.json()["importados"] == 18
        with open(EXEMPLOS / "base_exemplo_emop.csv", "rb") as f:
            r = cli.post("/api/bases/importar", files={"arquivo": ("emop.csv", f)}, data={"fonte": "EMOP", "data_base": "2026-10"})
        assert r.json()["importados"] == 6
        with open(EXEMPLOS / "historico_exemplo.csv", "rb") as f:
            r = cli.post("/api/historico/importar", files={"arquivo": ("hist.csv", f)}, data={"origem": "obra antiga"})
        assert r.json()["importados"] == 10

        p = cli.post("/api/projetos", json={"nome": "Reforma escola", "data_base": "2026-10"}).json()
        with open(EXEMPLOS / "planilha_edital_exemplo.csv", "rb") as f:
            r = cli.post(f"/api/projetos/{p['id']}/itens/importar", files={"arquivo": ("edital.csv", f)})
        assert r.json()["importados"] == 11

        cont = cli.post(f"/api/projetos/{p['id']}/precificar").json()
        assert cont["codigo"] == 2
        assert cont["similaridade"] >= 6
        assert cont["historico"] >= 1

        itens = {i["item"]: i for i in cli.get(f"/api/projetos/{p['id']}/itens").json()}
        assert itens["1.2"]["codigo"] == "90090" and itens["1.2"]["metodo_preco"] == "codigo"
        assert itens["2.1"]["codigo"] == "90040"
        assert itens["4.1"]["metodo_preco"] == "historico"

        # Edição manual confirma o item e não é sobrescrita na próxima precificação
        cli.patch(f"/api/itens/{itens['4.2']['id']}", json={"custo_unitario": 99.0, "confirmado": True})
        cli.post(f"/api/projetos/{p['id']}/precificar")
        assert cli.get(f"/api/projetos/{p['id']}/itens").json()[-2]["custo_unitario"] == 99.0

        orc = cli.get(f"/api/projetos/{p['id']}/orcamento").json()
        assert orc["total_preco"] > orc["total_custo"] > 0
        assert any("duplicidade" in a["mensagem"] for a in orc["alertas"])  # 2.4 e 4.3

        r = cli.get(f"/api/projetos/{p['id']}/exportar.xlsx")
        assert r.status_code == 200 and r.content[:2] == b"PK"

        r = cli.post(f"/api/projetos/{p['id']}/analisar", json={})
        assert r.status_code == 400  # sem documentos


def test_analise_ia_cria_itens(monkeypatch):
    """Simula a resposta da IA para testar o fluxo de análise sem chamar a API."""
    from backend.app import main as m

    resposta = {
        "resumo_executivo": "Reforma de escola.", "premissas": ["Data-base 2026-10"],
        "escopo": {"tipo_obra": "edificacoes", "orgao": "Prefeitura X"},
        "divergencias": [], "omissoes": [], "riscos_tecnicos": [], "riscos_financeiros": [],
        "exigencias_habilitacao": [], "duvidas_rfi": [], "recomendacoes": [], "observacoes_composicao": [], "conclusao": "ok",
        "itens": [
            {"item": "1.1", "descricao": "Locação de obra", "unidade": "M", "quantidade": 50, "disciplina": "Preliminares",
             "origem_quantidade": "planta de situação", "fonte_referencia": "sinapi", "codigo_referencia": "90090",
             "preco_unitario_edital": None, "omissao_do_edital": False},
            {"item": "", "descricao": "Limpeza final da obra", "unidade": "m²", "quantidade": None, "disciplina": "Preliminares",
             "origem_quantidade": "estimativa: área construída", "fonte_referencia": "", "codigo_referencia": "",
             "preco_unitario_edital": None, "omissao_do_edital": True},
        ],
    }
    monkeypatch.setattr(m.ia, "analisar_documentos", lambda docs, contexto="": resposta)
    with TestClient(app) as cli:
        p = cli.post("/api/projetos", json={"nome": "IA"}).json()
        with open(EXEMPLOS / "planilha_edital_exemplo.csv", "rb") as f:
            assert cli.post(f"/api/projetos/{p['id']}/documentos", files={"arquivo": ("planilha.csv", f)}, data={"tipo": "planilha"}).status_code == 200
        r = cli.post(f"/api/projetos/{p['id']}/analisar", json={"contexto": "teste"})
        assert r.status_code == 200, r.text
        assert r.json()["orgao"] == "Prefeitura X"
        itens = cli.get(f"/api/projetos/{p['id']}/itens").json()
        assert [i["unidade"] for i in itens] == ["m", "m2"]
        assert itens[0]["fonte_edital"] == "SINAPI"
        assert "omissão" in itens[1]["alertas"][0]

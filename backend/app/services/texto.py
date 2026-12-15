"""Normalização de descrições e unidades de serviços de engenharia."""
from __future__ import annotations

import re
import unicodedata

# Abreviações comuns em SINAPI/SICRO/EMOP/SCO, expandidas para que
# descrições escritas de formas diferentes fiquem parecidas.
ABREVIACOES = {
    "conc": "concreto",
    "est": "estrutural",
    "arg": "argamassa",
    "alv": "alvenaria",
    "rev": "revestimento",
    "exec": "execucao",
    "fornec": "fornecimento",
    "forn": "fornecimento",
    "inst": "instalacao",
    "esp": "espessura",
    "diam": "diametro",
    "tubo pvc": "tubo pvc",
    "c/": "com",
    "s/": "sem",
    "p/": "para",
    "ref": "referencia",
    "incl": "inclusive",
    "transp": "transporte",
    "escav": "escavacao",
    "mec": "mecanizada",
    "man": "manual",
    "pav": "pavimentacao",
    "impermeab": "impermeabilizacao",
}

# Unidades equivalentes -> forma canônica
UNIDADES = {
    "m2": "m2", "m²": "m2", "mq": "m2", "metro quadrado": "m2",
    "m3": "m3", "m³": "m3", "metro cubico": "m3",
    "m": "m", "ml": "m", "metro": "m", "metro linear": "m",
    "un": "un", "und": "un", "unid": "un", "unidade": "un", "pc": "un", "peca": "un", "cj": "cj", "conj": "cj",
    "kg": "kg", "t": "t", "ton": "t", "tonelada": "t",
    "h": "h", "hr": "h", "hora": "h", "chp": "chp", "chi": "chi",
    "l": "l", "litro": "l",
    "mes": "mes", "mês": "mes",
    "vb": "vb", "verba": "vb", "gl": "vb", "global": "vb",
    "dia": "dia",
    "km": "km", "txkm": "txkm", "t.km": "txkm", "tkm": "txkm", "m3xkm": "m3xkm", "m3.km": "m3xkm",
}


def sem_acentos(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))


def _singular(p: str) -> str:
    """Stemming mínimo de plural: alvenarias -> alvenaria, tubos -> tubo, pvcs -> pvc."""
    if len(p) > 4 and not p[0].isdigit():
        if p.endswith("oes") or p.endswith("aes"):
            return p[:-3] + "ao"
        if p.endswith("is") and not p.endswith("ois"):
            return p[:-2] + "l"
        if p.endswith("s") and not p.endswith("ss"):
            return p[:-1]
    return p


def normalizar_descricao(texto: str) -> str:
    t = sem_acentos((texto or "").lower())
    t = t.replace("c/", " com ").replace("s/", " sem ").replace("p/", " para ")
    t = re.sub(r"(\d),(\d)", r"\1.\2", t)  # 0,15 -> 0.15
    t = re.sub(r"[^a-z0-9.%/x ]+", " ", t)
    palavras = []
    for p in t.split():
        p = p.strip(".")
        p = ABREVIACOES.get(p, p)
        palavras.append(_singular(p))
    return " ".join(w for w in palavras if w)


def normalizar_unidade(unidade: str) -> str:
    u = sem_acentos((unidade or "").strip().lower()).replace(" ", "")
    u = u.replace("²", "2").replace("³", "3")
    return UNIDADES.get(u, u)


def unidades_compativeis(a: str, b: str) -> bool:
    return normalizar_unidade(a) == normalizar_unidade(b)


def numeros(texto: str) -> set[str]:
    """Números presentes na descrição (bitolas, espessuras, fck...)."""
    return set(re.findall(r"\d+(?:\.\d+)?", normalizar_descricao(texto)))


def parse_numero_br(valor) -> float | None:
    """Converte '1.234,56', '1234.56', 'R$ 12,00' ou números em float."""
    if valor is None:
        return None
    if isinstance(valor, (int, float)):
        return None if valor != valor else float(valor)  # NaN != NaN
    s = str(valor).strip().replace("R$", "").replace(" ", "")
    if not s or s in {"-", "--"}:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None

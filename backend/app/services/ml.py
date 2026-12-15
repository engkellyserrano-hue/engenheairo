"""Aprendizado de máquina do sistema.

1. ``IndiceReferencia``: casa cada item do orçamento com a composição mais
   parecida das bases de preço (TF-IDF de palavras + n-gramas de caracteres,
   similaridade de cosseno), com ajustes por unidade e por números da
   descrição (bitola, espessura, fck...).
2. ``EstimadorHistorico``: estima custo unitário de itens sem referência a
   partir de orçamentos antigos (regressão kNN ponderada por similaridade,
   só entre itens de mesma unidade), com faixa e grau de confiança.

Os dois são explicáveis: cada sugestão vem com os vizinhos que a sustentam,
para que o orçamentista confirme ou corrija.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy.sparse import hstack
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import linear_kernel

from .texto import normalizar_descricao, normalizar_unidade, numeros

STOPWORDS = {"de", "da", "do", "das", "dos", "em", "com", "sem", "para", "a", "o", "e", "na", "no", "ou", "por", "ate", "x"}
PESO_COBERTURA = 0.4  # peso da fração de termos da consulta presentes na referência
PESO_UNIDADE_DIFERENTE = 0.75  # multiplica o score quando a unidade não bate
PESO_NUMEROS_DIFERENTES = 0.85  # quando bitolas/espessuras divergem
BONUS_FONTE_PRIORITARIA = 0.03  # desempate por fonte preferida (por posição)


def _termos(texto_normalizado: str) -> set[str]:
    return {t for t in texto_normalizado.split() if t not in STOPWORDS and len(t) > 1}


def _cobertura(consulta: set[str], referencia: set[str]) -> float:
    """Fração dos termos da consulta que aparecem na referência.

    Descrições de edital costumam ser curtas e as das bases, longas; o cosseno
    sozinho penaliza isso. A cobertura mede se o essencial da consulta está lá.
    """
    if not consulta:
        return 0.0
    return len(consulta & referencia) / len(consulta)


class _Vetorizador:
    def __init__(self) -> None:
        self.palavras = TfidfVectorizer(ngram_range=(1, 2), min_df=1, sublinear_tf=True)
        self.caracteres = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=1, sublinear_tf=True)

    def fit_transform(self, textos: list[str]):
        a = self.palavras.fit_transform(textos)
        b = self.caracteres.fit_transform(textos)
        return self._combinar(a, b)

    def transform(self, textos: list[str]):
        return self._combinar(self.palavras.transform(textos), self.caracteres.transform(textos))

    @staticmethod
    def _combinar(a, b):
        m = hstack([a * math.sqrt(0.5), b * math.sqrt(0.5)]).tocsr()
        return m


@dataclass
class Candidato:
    ref_id: int
    fonte: str
    codigo: str
    descricao: str
    unidade: str
    preco: float | None
    score: float
    motivo: str

    def to_dict(self) -> dict:
        return self.__dict__.copy()


class IndiceReferencia:
    """Índice de busca semântica-lexical sobre as bases de preço."""

    def __init__(self, referencias: list[dict]):
        """referencias: dicts com id, fonte, codigo, descricao, unidade, preco_desonerado, preco_nao_desonerado."""
        self.refs = referencias
        self._por_codigo = {(r["fonte"].upper(), str(r["codigo"]).strip()): r for r in referencias}
        self._vet = _Vetorizador()
        textos = [normalizar_descricao(r["descricao"]) for r in referencias]
        self._termos = [_termos(t) for t in textos]
        self._matriz = self._vet.fit_transform(textos) if referencias else None
        self._unidades = [normalizar_unidade(r["unidade"]) for r in referencias]
        self._numeros = [numeros(r["descricao"]) for r in referencias]

    @staticmethod
    def _preco(ref: dict, desonerado: bool) -> float | None:
        chave = "preco_desonerado" if desonerado else "preco_nao_desonerado"
        outra = "preco_nao_desonerado" if desonerado else "preco_desonerado"
        return ref.get(chave) if ref.get(chave) is not None else ref.get(outra)

    def por_codigo(self, fonte: str, codigo: str) -> dict | None:
        codigo = str(codigo or "").strip()
        if not codigo:
            return None
        if fonte:
            return self._por_codigo.get((fonte.upper(), codigo))
        # Sem fonte informada: aceita se o código for único entre as fontes
        achados = [r for (f, c), r in self._por_codigo.items() if c == codigo]
        return achados[0] if len(achados) == 1 else None

    def buscar(
        self,
        descricao: str,
        unidade: str = "",
        fontes: list[str] | None = None,
        desonerado: bool = False,
        k: int = 5,
    ) -> list[Candidato]:
        if not self.refs or not descricao.strip():
            return []
        q_norm = normalizar_descricao(descricao)
        q = self._vet.transform([q_norm])
        sims = linear_kernel(q, self._matriz).ravel()
        termos_q = _termos(q_norm)
        fontes_up = [f.upper() for f in (fontes or [])]
        u = normalizar_unidade(unidade)
        nums_q = numeros(descricao)

        # Pré-seleciona os mais parecidos antes de aplicar ajustes
        n_pre = min(len(sims), max(k * 10, 50))
        idx = np.argpartition(-sims, n_pre - 1)[:n_pre]
        resultado: list[Candidato] = []
        for i in idx:
            ref = self.refs[i]
            if fontes_up and ref["fonte"].upper() not in fontes_up:
                continue
            score = (1 - PESO_COBERTURA) * float(sims[i]) + PESO_COBERTURA * _cobertura(termos_q, self._termos[i])
            motivos = []
            if u and self._unidades[i] and self._unidades[i] != u:
                score *= PESO_UNIDADE_DIFERENTE
                motivos.append(f"unidade diferente ({self._unidades[i]} x {u})")
            if nums_q and self._numeros[i] and not (nums_q & self._numeros[i]):
                score *= PESO_NUMEROS_DIFERENTES
                motivos.append("dimensões/bitolas divergentes")
            if fontes_up:
                pos = fontes_up.index(ref["fonte"].upper())
                score += BONUS_FONTE_PRIORITARIA * (len(fontes_up) - pos) / len(fontes_up)
            resultado.append(
                Candidato(
                    ref_id=ref["id"],
                    fonte=ref["fonte"],
                    codigo=str(ref["codigo"]),
                    descricao=ref["descricao"],
                    unidade=ref["unidade"],
                    preco=self._preco(ref, desonerado),
                    score=round(min(score, 1.0), 4),
                    motivo="; ".join(motivos) or "descrição similar",
                )
            )
        resultado.sort(key=lambda c: c.score, reverse=True)
        return resultado[:k]


@dataclass
class Estimativa:
    valor: float
    minimo: float
    maximo: float
    confianca: float
    vizinhos: list[dict]


class EstimadorHistorico:
    """Regressão kNN sobre orçamentos antigos."""

    def __init__(self, historico: list[dict], k: int = 7, sim_minima: float = 0.25):
        self.hist = [h for h in historico if h.get("custo_unitario") and h["custo_unitario"] > 0]
        self.k = k
        self.sim_minima = sim_minima
        self._vet = _Vetorizador()
        self._matriz = (
            self._vet.fit_transform([normalizar_descricao(h["descricao"]) for h in self.hist]) if self.hist else None
        )
        self._unidades = [normalizar_unidade(h.get("unidade", "")) for h in self.hist]

    @property
    def treinado(self) -> bool:
        return bool(self.hist)

    def estimar(self, descricao: str, unidade: str = "") -> Estimativa | None:
        if not self.hist:
            return None
        q = self._vet.transform([normalizar_descricao(descricao)])
        sims = linear_kernel(q, self._matriz).ravel()
        u = normalizar_unidade(unidade)
        ordem = np.argsort(-sims)
        vizinhos = []
        for i in ordem:
            if sims[i] < self.sim_minima:
                break
            if u and self._unidades[i] and self._unidades[i] != u:
                continue  # preço por m2 não serve para estimar preço por m3
            vizinhos.append((float(sims[i]), self.hist[i]))
            if len(vizinhos) >= self.k:
                break
        if not vizinhos:
            return None
        pesos = np.array([s**2 for s, _ in vizinhos])
        # Média ponderada em escala log: preços têm distribuição assimétrica
        logs = np.array([math.log(h["custo_unitario"]) for _, h in vizinhos])
        media = float(np.exp(np.sum(pesos * logs) / np.sum(pesos)))
        valores = [h["custo_unitario"] for _, h in vizinhos]
        dispersao = float(np.std(logs)) if len(logs) > 1 else 0.5
        sim_media = float(np.average([s for s, _ in vizinhos], weights=pesos))
        # Confiança: cai com dispersão alta e com poucos vizinhos
        confianca = sim_media * math.exp(-dispersao) * min(1.0, len(vizinhos) / 3)
        return Estimativa(
            valor=round(media, 2),
            minimo=round(min(valores), 2),
            maximo=round(max(valores), 2),
            confianca=round(confianca, 3),
            vizinhos=[
                {
                    "descricao": h["descricao"],
                    "unidade": h.get("unidade", ""),
                    "custo_unitario": h["custo_unitario"],
                    "origem": h.get("origem", ""),
                    "similaridade": round(s, 3),
                }
                for s, h in vizinhos
            ],
        )

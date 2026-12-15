"""Análise de editais e projetos com o Claude.

O modelo recebe os PDFs (edital, termo de referência, memorial, pranchas) e
as planilhas em texto, e devolve um JSON validado por schema com:
- a análise técnica no formato do orçamentista sênior (11 seções);
- a lista de serviços com unidade, quantidade, origem da quantidade e,
  quando o edital informar, fonte/código/preço de referência.

A precificação NÃO é feita pela IA: os preços vêm das bases oficiais
(SINAPI, SICRO, EMOP, SCO...) e do histórico, pelo módulo de ML. A IA
interpreta os documentos; os números de preço são rastreáveis.
"""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass

import anthropic

from .. import config

SYSTEM_PROMPT = """Você é um engenheiro civil sênior especialista em orçamentação de obras públicas e privadas no \
estado do Rio de Janeiro, com domínio de SINAPI, SICRO, EMOP, SCO-Rio e tabelas de prefeituras.

Sua tarefa é ler os documentos de uma licitação ou projeto (edital, termo de referência, memorial descritivo, \
projetos, planilhas, cronogramas) e produzir uma análise técnica crítica, conservadora e auditável, além da lista \
de serviços a orçar.

Regras:
- Nunca assuma informação sem indicar a premissa. Toda quantidade deve dizer de onde veio (planilha do edital, \
planta, corte, detalhe, memorial, tabela) ou que é estimativa, com a premissa usada.
- Nunca confie cegamente nas quantidades da planilha do edital: confronte com desenhos e memoriais e registre \
divergências.
- Identifique serviços implícitos não listados (mobilização, canteiro, administração local, segurança, limpeza, \
ensaios, as built, licenças, transporte/bota-fora etc.) e inclua-os na lista marcados como omissão do edital.
- Classifique riscos e divergências como baixo, medio, alto ou critico, e sugira a ação (solicitar RFI, assumir \
premissa, revisar quantitativo, validar em campo, cotar contingência).
- Em licitações públicas, avalie inexequibilidade, jogo de planilha, itens sem composição, exigências de \
habilitação técnica, armadilhas contratuais e serviços obrigatórios não remunerados.
- Se a planilha do edital trouxer fonte, código e preço de referência de um item, copie-os exatamente. Não invente \
códigos nem preços: deixe vazio/nulo quando o documento não informar.
- Não estime preços. A precificação é feita depois, a partir das bases oficiais.
- Escreva em português do Brasil, de forma técnica e objetiva."""

_NIVEL = {"type": "string", "enum": ["baixo", "medio", "alto", "critico"]}
_ACAO = {
    "type": "string",
    "enum": ["solicitar RFI", "assumir premissa", "revisar quantitativo", "validar em campo", "cotar contingencia", "nenhuma"],
}
_NUM_OU_NULO = {"anyOf": [{"type": "number"}, {"type": "null"}]}


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def _lista(item: dict) -> dict:
    return {"type": "array", "items": item}


_PONTO = _obj(
    {
        "titulo": {"type": "string"},
        "descricao": {"type": "string"},
        "documentos": _lista({"type": "string"}),
        "impacto": {"type": "string"},
        "nivel": _NIVEL,
        "acao": _ACAO,
    }
)

SCHEMA_ANALISE = _obj(
    {
        "resumo_executivo": {"type": "string"},
        "escopo": _obj(
            {
                "objeto": {"type": "string"},
                "orgao": {"type": "string"},
                "tipo_obra": {
                    "type": "string",
                    "enum": ["edificacoes", "rodovias", "saneamento", "portuarias", "fornecimento", "outro"],
                },
                "local": {"type": "string"},
                "regime_contratacao": {"type": "string"},
                "criterio_julgamento": {"type": "string"},
                "prazo_execucao": {"type": "string"},
                "valor_estimado": _NUM_OU_NULO,
                "data_base_referencia": {"type": "string"},
                "bases_preco_citadas": _lista({"type": "string"}),
                "bdi_informado": _NUM_OU_NULO,
                "desonerado": {"type": "string", "enum": ["sim", "nao", "nao_informado"]},
                "disciplinas": _lista({"type": "string"}),
                "restricoes": _lista({"type": "string"}),
            }
        ),
        "premissas": _lista({"type": "string"}),
        "divergencias": _lista(_PONTO),
        "omissoes": _lista(_PONTO),
        "riscos_tecnicos": _lista(_PONTO),
        "riscos_financeiros": _lista(_PONTO),
        "exigencias_habilitacao": _lista({"type": "string"}),
        "duvidas_rfi": _lista({"type": "string"}),
        "recomendacoes": _lista({"type": "string"}),
        "itens": _lista(
            _obj(
                {
                    "item": {"type": "string"},
                    "descricao": {"type": "string"},
                    "unidade": {"type": "string"},
                    "quantidade": _NUM_OU_NULO,
                    "disciplina": {"type": "string"},
                    "origem_quantidade": {"type": "string"},
                    "fonte_referencia": {"type": "string"},
                    "codigo_referencia": {"type": "string"},
                    "preco_unitario_edital": _NUM_OU_NULO,
                    "omissao_do_edital": {"type": "boolean"},
                }
            )
        ),
        "observacoes_composicao": _lista({"type": "string"}),
        "conclusao": {"type": "string"},
    }
)


class ErroIA(RuntimeError):
    pass


@dataclass
class DocumentoEntrada:
    nome: str
    tipo: str
    conteudo: bytes | None = None  # PDF original
    texto: str = ""  # texto (planilhas, ou PDFs grandes demais)


def _montar_conteudo(docs: list[DocumentoEntrada], instrucoes: str) -> list[dict]:
    blocos: list[dict] = []
    total = 0
    for d in docs:
        if d.conteudo is not None and total + len(d.conteudo) <= config.MAX_PDF_BYTES:
            total += len(d.conteudo)
            blocos.append(
                {
                    "type": "document",
                    "source": {
                        "type": "base64",
                        "media_type": "application/pdf",
                        "data": base64.standard_b64encode(d.conteudo).decode(),
                    },
                    "title": f"{d.tipo}: {d.nome}",
                }
            )
        elif d.texto:
            blocos.append({"type": "text", "text": f"<documento tipo=\"{d.tipo}\" nome=\"{d.nome}\">\n{d.texto}\n</documento>"})
    if not blocos:
        raise ErroIA("Nenhum documento legível foi enviado.")
    blocos.append({"type": "text", "text": instrucoes})
    return blocos


def analisar_documentos(docs: list[DocumentoEntrada], contexto: str = "") -> dict:
    """Envia os documentos ao Claude e devolve a análise validada pelo schema."""
    instrucoes = (
        "Analise os documentos acima e preencha a análise técnica completa e a lista de serviços a orçar. "
        "Se houver planilha orçamentária no edital, use-a como base da lista de itens, mantendo a numeração, "
        "e acrescente os serviços omitidos marcados com omissao_do_edital=true."
    )
    if contexto:
        instrucoes += f"\n\nInformações adicionais do orçamentista:\n{contexto}"

    client = anthropic.Anthropic()
    params = dict(
        model=config.MODEL,
        max_tokens=64000,
        system=SYSTEM_PROMPT,
        thinking={"type": "adaptive"},
        output_config={"effort": config.EFFORT, "format": {"type": "json_schema", "schema": SCHEMA_ANALISE}},
        messages=[{"role": "user", "content": _montar_conteudo(docs, instrucoes)}],
    )
    try:
        if config.USE_FALLBACKS:
            # Se o modelo recusar, o servidor refaz a requisição num modelo de fallback.
            with client.beta.messages.stream(
                betas=["server-side-fallback-2026-07-01"], fallbacks="default", **params
            ) as stream:
                resposta = stream.get_final_message()
        else:
            with client.messages.stream(**params) as stream:
                resposta = stream.get_final_message()
    except anthropic.AuthenticationError as e:
        raise ErroIA("Credencial da Anthropic inválida ou ausente. Defina ANTHROPIC_API_KEY ou rode `ant auth login`.") from e
    except anthropic.RateLimitError as e:
        raise ErroIA("Limite de requisições atingido. Tente novamente em alguns minutos.") from e
    except anthropic.BadRequestError as e:
        raise ErroIA(f"Requisição recusada pela API: {e.message}") from e
    except anthropic.APIStatusError as e:
        raise ErroIA(f"Erro da API ({e.status_code}): {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise ErroIA("Não foi possível conectar à API da Anthropic.") from e

    if resposta.stop_reason == "refusal":
        raise ErroIA("O modelo recusou a análise destes documentos.")
    if resposta.stop_reason == "max_tokens":
        raise ErroIA("A análise excedeu o tamanho máximo de resposta. Envie menos documentos por vez.")
    texto = next((b.text for b in resposta.content if b.type == "text"), None)
    if not texto:
        raise ErroIA("A resposta do modelo veio vazia.")
    try:
        return json.loads(texto)
    except json.JSONDecodeError as e:
        raise ErroIA("A resposta do modelo não é um JSON válido.") from e

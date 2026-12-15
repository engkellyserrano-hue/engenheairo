# EngenheAIro

Sistema web que usa IA e aprendizado de máquina para analisar editais e projetos de obras e montar orçamentos, com foco no estado do Rio de Janeiro (SINAPI, SICRO, EMOP, SCO-Rio e tabelas de prefeituras).

## O que ele faz

1. **Lê os documentos da licitação** (edital, termo de referência, memorial, pranchas em PDF, planilhas). O Claude age como um orçamentista sênior e devolve uma análise estruturada:
   resumo executivo, escopo, premissas, divergências, omissões, riscos técnicos e financeiros (classificados de baixo a crítico, com ação sugerida), exigências de habilitação, dúvidas para RFI, recomendações e a **lista de serviços**, com a origem de cada quantidade.
2. **Precifica os itens a partir das bases de referência**, sem preços inventados pela IA:
   - código informado no edital (ex.: SINAPI 90090) → preço direto da base;
   - senão, **ML de similaridade** (TF-IDF de palavras e caracteres + cobertura de termos, com penalidade por unidade e por bitola/espessura diferentes) encontra a composição mais parecida nas fontes prioritárias;
   - senão, **regressão kNN sobre orçamentos antigos** estima o custo, com faixa e grau de confiança;
   - senão, o item fica marcado para composição própria ou cotação.
3. **BDI pela fórmula do TCU** (Acórdão 2622/2013), com alerta quando uma parcela sai da faixa de referência do tipo de obra.
4. **Auditoria**: curva ABC, possível sobrepreço/jogo de planilha (item da curva A muito acima da referência), risco de inexequibilidade, duplicidades, unidades incompatíveis, itens sem preço ou sem quantidade.
5. **Exporta para Excel**: planilha sintética com fórmulas, curva ABC, composição do BDI, alertas e a análise técnica.

O orçamentista revisa tudo: cada item mostra os candidatos encontrados e de onde veio o preço; itens confirmados não são alterados quando se precifica de novo.

## Telas

Capturas com os dados de exemplo fictícios de `data/exemplos/`:

| Itens precificados | Auditoria |
|---|---|
| ![Itens e preços](docs/telas/2-itens.png) | ![Resumo e auditoria](docs/telas/4-resumo.png) |

Outras telas em [`docs/telas/`](docs/telas/).

## Como rodar

Requer Python 3.10+.

```bash
pip install -r requirements.txt
cp .env.example .env            # opcional: ajuste modelo, esforço, banco
export ANTHROPIC_API_KEY=...     # ou: ant auth login
uvicorn backend.app.main:app --reload --port 8000
```

Abra http://localhost:8000.

Sem credencial da Anthropic, tudo funciona exceto a etapa “Analisar documentos”: dá para importar a planilha do edital diretamente e precificar.

### Primeiro uso

1. Em **Bases de preço**, importe as planilhas oficiais da data-base do edital (XLSX ou CSV). O importador encontra sozinho a linha de cabeçalho e as colunas de código, descrição, unidade e preço. Para a SINAPI, importe o arquivo não desonerado e depois o desonerado da mesma data-base com “Mesclar” marcado.
2. Importe seus **orçamentos antigos** (descrição, unidade, preço unitário): quanto mais histórico, melhores as estimativas dos itens sem referência oficial.
3. Crie um **projeto**, envie os documentos e clique em **Analisar documentos**.
4. Na aba **Itens e preços**, clique em **Precificar itens** e revise os itens com selo laranja/vermelho.
5. Ajuste o **BDI**, confira a **auditoria** e exporte o Excel.

Em `data/exemplos/` há arquivos **fictícios** para testar o fluxo sem as bases reais.

## Testes

```bash
python -m pytest backend/tests
```

## Estrutura

```
backend/app/
  main.py                 API (FastAPI) e servidor do frontend
  db.py                   modelo de dados (SQLite via SQLAlchemy)
  config.py               variáveis de ambiente
  services/
    ia.py                 análise de editais com o Claude (saída JSON validada por schema)
    ml.py                 casamento item → base (similaridade) e estimador por histórico (kNN)
    precificacao.py       ordem de decisão do preço de cada item
    bases_preco.py        importador genérico de SINAPI/SICRO/EMOP/SCO/prefeituras/base própria
    orcamento.py          BDI (TCU), totais, curva ABC e regras de auditoria
    exportar.py           geração do Excel
    documentos.py         leitura de PDF e planilhas
    texto.py              normalização de descrições, unidades e números
frontend/                 interface web (HTML/CSS/JS, sem build)
data/exemplos/            dados fictícios para teste
```

## Configuração

| Variável | Padrão | Uso |
|---|---|---|
| `ANTHROPIC_API_KEY` | — | Credencial da API (ou `ant auth login`) |
| `ENGENHEAIRO_MODEL` | `claude-opus-5-5` | Modelo da análise |
| `ENGENHEAIRO_EFFORT` | `high` | Profundidade de raciocínio: `low` a `max` |
| `ENGENHEAIRO_FALLBACKS` | `1` | Se o modelo recusar a análise, o servidor da Anthropic refaz a requisição num modelo de fallback |
| `ENGENHEAIRO_DB` | `sqlite:///data/engenheairo.db` | Banco de dados |
| `ENGENHEAIRO_UPLOADS` | `data/uploads` | Pasta dos arquivos enviados |

## Limites atuais e próximos passos

- A análise envia até ~30 MB de PDFs por requisição (limite da API: 32 MB e 600 páginas). Acima disso, os PDFs seguintes vão como texto extraído, sem as imagens das pranchas. Próximo passo: dividir a análise por disciplina.
- Arquivos DWG/IFC não são lidos; exporte as pranchas em PDF.
- A análise roda de forma síncrona (a tela espera). Para editais grandes, mover para uma fila de tarefas.
- O casamento por similaridade é léxico. Próximos passos: aprender com as confirmações do orçamentista (cada item confirmado vira exemplo de treino) e usar embeddings para sinônimos técnicos.
- Composições analíticas (insumos, coeficientes, produtividade) ainda não são abertas: o sistema trabalha no nível da composição/preço unitário.
- Cronograma físico-financeiro e encargos sociais detalhados ainda não estão implementados.
- Não há login de usuários; para uso em equipe, adicionar autenticação antes de expor na rede.

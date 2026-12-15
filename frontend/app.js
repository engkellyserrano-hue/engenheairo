"use strict";

// ------------------------------------------------------------ utilidades
const $ = (sel, raiz = document) => raiz.querySelector(sel);
const $$ = (sel, raiz = document) => [...raiz.querySelectorAll(sel)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const brl = (v) => (v == null ? "—" : Number(v).toLocaleString("pt-BR", { style: "currency", currency: "BRL" }));
const num = (v, d = 2) => (v == null ? "—" : Number(v).toLocaleString("pt-BR", { maximumFractionDigits: d }));
const pct = (v) => (v == null ? "—" : `${Number(v).toLocaleString("pt-BR", { maximumFractionDigits: 2 })}%`);

async function api(caminho, opcoes = {}) {
  const init = { ...opcoes };
  if (init.json !== undefined) {
    init.body = JSON.stringify(init.json);
    init.headers = { "Content-Type": "application/json" };
    delete init.json;
  }
  const r = await fetch(caminho, init);
  const tipo = r.headers.get("content-type") || "";
  const corpo = tipo.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new Error((corpo && corpo.detail) || `Erro ${r.status}`);
  return corpo;
}

function toast(msg, erro = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (erro ? " erro" : "");
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.hidden = true), erro ? 9000 : 4000);
}

async function ocupado(msg, fn) {
  $("#carregando-msg").textContent = msg;
  $("#carregando").hidden = false;
  try {
    return await fn();
  } catch (e) {
    toast(e.message, true);
  } finally {
    $("#carregando").hidden = true;
  }
}

function montar(idTemplate) {
  const app = $("#app");
  app.replaceChildren($(idTemplate).content.cloneNode(true));
  return app;
}

// ------------------------------------------------------------ status
let STATUS = null;
async function carregarStatus() {
  STATUS = await api("/api/status");
  const bases = STATUS.bases.reduce((s, b) => s + b.itens, 0);
  $("#status").innerHTML = `
    <div><span class="pt" style="background:${STATUS.ia_configurada ? "#4ade80" : "#fbbf24"}"></span>IA ${STATUS.ia_configurada ? "configurada" : "sem credencial"}</div>
    <div>${num(bases, 0)} preços de referência</div>
    <div>${num(STATUS.historico_itens, 0)} itens de histórico</div>`;
}

// ------------------------------------------------------------ rotas
async function rotear() {
  const h = location.hash || "#/projetos";
  $$(".lateral nav a").forEach((a) => a.classList.toggle("ativo", h.startsWith(`#/${a.dataset.nav}`)));
  const m = h.match(/^#\/projetos\/(\d+)/);
  if (m) return telaProjeto(Number(m[1]));
  if (h.startsWith("#/bases")) return telaBases();
  return telaProjetos();
}
window.addEventListener("hashchange", rotear);

// ------------------------------------------------------------ projetos
async function telaProjetos() {
  montar("#tpl-projetos");
  $("#form-projeto").onsubmit = async (ev) => {
    ev.preventDefault();
    const f = new FormData(ev.target);
    await ocupado("Criando projeto…", async () => {
      const p = await api("/api/projetos", {
        method: "POST",
        json: {
          nome: f.get("nome"), orgao: f.get("orgao"), uf: f.get("uf"), data_base: f.get("data_base"),
          desonerado: f.get("desonerado") === "on",
          fontes_prioritarias: f.get("fontes").split(",").map((s) => s.trim()).filter(Boolean),
        },
      });
      location.hash = `#/projetos/${p.id}`;
    });
  };
  const lista = await api("/api/projetos");
  const t = $("#lista-projetos");
  if (!lista.length) return (t.outerHTML = '<p class="vazio">Nenhum projeto ainda.</p>');
  t.innerHTML = `<tr><th>Obra</th><th>Órgão</th><th>Data-base</th><th class="num">Docs</th><th class="num">Itens</th><th>Análise</th><th></th></tr>` +
    lista.map((p) => `<tr class="clicavel" data-id="${p.id}"><td>${esc(p.nome)}</td><td>${esc(p.orgao)}</td><td>${esc(p.data_base)}</td>
      <td class="num">${p.n_documentos}</td><td class="num">${p.n_itens}</td><td>${p.tem_analise ? '<span class="selo ok">feita</span>' : "—"}</td>
      <td><button class="link perigo" data-del="${p.id}">excluir</button></td></tr>`).join("");
  t.onclick = async (ev) => {
    const del = ev.target.dataset.del;
    if (del) {
      ev.stopPropagation();
      if (confirm("Excluir este projeto e todos os seus itens?")) {
        await ocupado("Excluindo…", () => api(`/api/projetos/${del}`, { method: "DELETE" }));
        telaProjetos();
      }
      return;
    }
    const tr = ev.target.closest("tr[data-id]");
    if (tr) location.hash = `#/projetos/${tr.dataset.id}`;
  };
}

// ------------------------------------------------------------ bases
async function telaBases() {
  montar("#tpl-bases");
  await carregarStatus();
  const tb = $("#lista-bases");
  tb.innerHTML = STATUS.bases.length
    ? `<tr><th>Fonte</th><th>UF</th><th>Data-base</th><th class="num">Itens</th><th></th></tr>` +
      STATUS.bases.map((b) => `<tr><td>${esc(b.fonte)}</td><td>${esc(b.uf)}</td><td>${esc(b.data_base) || "—"}</td><td class="num">${num(b.itens, 0)}</td>
        <td><button class="link perigo" data-fonte="${esc(b.fonte)}" data-uf="${esc(b.uf)}" data-db="${esc(b.data_base)}">remover</button></td></tr>`).join("")
    : '<tr><td class="vazio">Nenhuma base importada. Veja os exemplos em data/exemplos.</td></tr>';
  tb.onclick = async (ev) => {
    const d = ev.target.dataset;
    if (!d.fonte || !confirm(`Remover a base ${d.fonte} ${d.db}?`)) return;
    await ocupado("Removendo…", () => api(`/api/bases?fonte=${encodeURIComponent(d.fonte)}&uf=${encodeURIComponent(d.uf)}&data_base=${encodeURIComponent(d.db)}`, { method: "DELETE" }));
    telaBases();
  };
  $("#hist-total").textContent = `${num(STATUS.historico_itens, 0)} itens de orçamentos antigos carregados.`;

  $("#form-base").onsubmit = async (ev) => {
    ev.preventDefault();
    const f = new FormData(ev.target);
    f.set("substituir", f.get("mesclar") === "on" ? "false" : "true");
    f.delete("mesclar");
    const r = await ocupado("Importando base…", () => api("/api/bases/importar", { method: "POST", body: f }));
    if (r) { toast(`${num(r.importados, 0)} preços importados (${r.ignorados} linhas sem preço ignoradas).`); telaBases(); }
  };
  $("#form-hist").onsubmit = async (ev) => {
    ev.preventDefault();
    const r = await ocupado("Importando histórico…", () => api("/api/historico/importar", { method: "POST", body: new FormData(ev.target) }));
    if (r) { toast(`${r.importados} itens de histórico importados.`); telaBases(); }
  };
  $("#form-busca").onsubmit = async (ev) => {
    ev.preventDefault();
    const f = new FormData(ev.target);
    const res = await api(`/api/bases/buscar?q=${encodeURIComponent(f.get("q"))}&unidade=${encodeURIComponent(f.get("unidade"))}`);
    $("#resultado-busca").innerHTML = res.length
      ? `<tr><th>Fonte</th><th>Código</th><th>Descrição</th><th>Und</th><th class="num">Preço</th><th class="num">Similaridade</th></tr>` +
        res.map((c) => `<tr><td>${esc(c.fonte)}</td><td>${esc(c.codigo)}</td><td>${esc(c.descricao)}<br><small class="aviso">${c.motivo === "descrição similar" ? "" : esc(c.motivo)}</small></td><td>${esc(c.unidade)}</td><td class="num">${brl(c.preco)}</td><td class="num">${pct(c.score * 100)}</td></tr>`).join("")
      : '<tr><td class="vazio">Nada encontrado.</td></tr>';
  };
}

// ------------------------------------------------------------ projeto
let PROJ = null;
let ITENS = [];

async function telaProjeto(id) {
  montar("#tpl-projeto");
  PROJ = await api(`/api/projetos/${id}`);
  $("#p-nome").textContent = PROJ.nome;
  $("#p-sub").textContent = [PROJ.orgao, PROJ.uf, PROJ.data_base && `data-base ${PROJ.data_base}`, PROJ.desonerado ? "desonerado" : "não desonerado", `fontes: ${PROJ.fontes_prioritarias.join(" › ")}`].filter(Boolean).join(" · ");
  $("#p-exportar").href = `/api/projetos/${id}/exportar.xlsx`;

  $$(".abas button").forEach((b) => (b.onclick = () => abrirAba(b.dataset.aba)));
  $("#form-doc").onsubmit = enviarDocs;
  $("#btn-analisar").onclick = analisar;
  $("#btn-precificar").onclick = precificar;
  $("#form-importar-itens").onsubmit = importarItens;
  $("#btn-novo-item").onclick = () => abrirItem(null);
  renderDocs();
  renderAnalise();
  abrirAba(PROJ.n_itens ? "itens" : "docs");
}

function abrirAba(nome) {
  $$(".abas button").forEach((b) => b.classList.toggle("ativa", b.dataset.aba === nome));
  $$("section.aba").forEach((s) => (s.hidden = s.dataset.aba !== nome));
  if (nome === "itens") carregarItens();
  if (nome === "bdi") carregarBdi();
  if (nome === "resumo") carregarResumo();
}

async function recarregarProjeto() {
  PROJ = await api(`/api/projetos/${PROJ.id}`);
}

function renderDocs() {
  const t = $("#lista-docs");
  if (!PROJ.documentos.length) return (t.innerHTML = '<tr><td class="vazio">Nenhum documento enviado.</td></tr>');
  t.innerHTML = `<tr><th>Arquivo</th><th>Tipo</th><th class="num">Páginas</th><th></th></tr>` +
    PROJ.documentos.map((d) => `<tr><td>${esc(d.nome)}</td><td>${esc(d.tipo)}</td><td class="num">${d.paginas || "—"}</td><td><button class="link perigo" data-doc="${d.id}">remover</button></td></tr>`).join("");
  t.onclick = async (ev) => {
    const id = ev.target.dataset.doc;
    if (!id) return;
    await ocupado("Removendo…", () => api(`/api/documentos/${id}`, { method: "DELETE" }));
    await recarregarProjeto();
    renderDocs();
  };
}

async function enviarDocs(ev) {
  ev.preventDefault();
  const form = ev.target;
  const arquivos = form.arquivo.files;
  const tipo = form.tipo.value;
  await ocupado("Enviando documentos…", async () => {
    for (const arq of arquivos) {
      const f = new FormData();
      f.append("arquivo", arq);
      f.append("tipo", tipo);
      await api(`/api/projetos/${PROJ.id}/documentos`, { method: "POST", body: f });
    }
    form.reset();
    await recarregarProjeto();
    renderDocs();
    toast(`${arquivos.length} documento(s) enviado(s).`);
  });
}

async function analisar() {
  const r = await ocupado("A IA está lendo os documentos. Editais grandes podem levar alguns minutos…", () =>
    api(`/api/projetos/${PROJ.id}/analisar`, { method: "POST", json: { contexto: $("#contexto").value } })
  );
  if (!r) return;
  PROJ = r;
  renderAnalise();
  toast(`Análise concluída: ${r.analise.itens.length} itens identificados. Agora precifique na etapa 2.`);
}

function lista(titulo, arr) {
  if (!arr || !arr.length) return "";
  return `<h3>${titulo}</h3><ul>${arr.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
}

function pontos(titulo, arr) {
  if (!arr || !arr.length) return "";
  const ordem = { critico: 0, alto: 1, medio: 2, baixo: 3 };
  return `<h3>${titulo} (${arr.length})</h3>` + [...arr].sort((a, b) => ordem[a.nivel] - ordem[b.nivel]).map((p) => `
    <div class="ponto ${esc(p.nivel)}"><span class="selo ${esc(p.nivel)}">${esc(p.nivel)}</span> <b>${esc(p.titulo)}</b><br>${esc(p.descricao)}
    <small>Impacto: ${esc(p.impacto)} · Ação: ${esc(p.acao)}${p.documentos?.length ? " · Docs: " + esc(p.documentos.join(", ")) : ""}</small></div>`).join("");
}

function renderAnalise() {
  const a = PROJ.analise;
  const alvo = $("#analise");
  if (!a) return (alvo.innerHTML = "");
  const e = a.escopo || {};
  const campo = (rot, v) => `<div><span>${rot}</span>${esc(Array.isArray(v) ? v.join(", ") : v ?? "—") || "—"}</div>`;
  alvo.innerHTML = `<div class="analise">
    <h3>1. Resumo executivo</h3><p>${esc(a.resumo_executivo)}</p>
    <h3>2. Escopo identificado</h3>
    <div class="escopo">${campo("Objeto", e.objeto)}${campo("Órgão", e.orgao)}${campo("Tipo de obra", e.tipo_obra)}${campo("Local", e.local)}
      ${campo("Regime de contratação", e.regime_contratacao)}${campo("Critério de julgamento", e.criterio_julgamento)}${campo("Prazo", e.prazo_execucao)}
      ${campo("Valor estimado", e.valor_estimado != null ? brl(e.valor_estimado) : "—")}${campo("Data-base", e.data_base_referencia)}
      ${campo("Bases citadas", e.bases_preco_citadas)}${campo("BDI informado", e.bdi_informado != null ? pct(e.bdi_informado) : "—")}
      ${campo("Desonerado", e.desonerado)}${campo("Disciplinas", e.disciplinas)}${campo("Restrições", e.restricoes)}</div>
    ${lista("3. Premissas adotadas", a.premissas)}
    ${pontos("4. Divergências", a.divergencias)}
    ${pontos("5. Omissões", a.omissoes)}
    ${pontos("6. Riscos técnicos", a.riscos_tecnicos)}
    ${pontos("7. Riscos financeiros", a.riscos_financeiros)}
    ${lista("Exigências de habilitação", a.exigencias_habilitacao)}
    ${lista("Dúvidas para RFI / pedido de esclarecimento", a.duvidas_rfi)}
    ${lista("8. Recomendações", a.recomendacoes)}
    <h3>9. Quantitativos e serviços</h3><p>${a.itens.length} itens enviados para a aba “Itens e preços”.</p>
    ${lista("10. Observações para composição de custos", a.observacoes_composicao)}
    <h3>11. Conclusão técnica</h3><p>${esc(a.conclusao)}</p></div>`;
}

// ------------------------------------------------------------ itens
const ROTULO_METODO = { codigo: "código do edital", similaridade: "similaridade", historico: "histórico (ML)", manual: "manual" };

async function carregarItens() {
  ITENS = await api(`/api/projetos/${PROJ.id}/itens`);
  const t = $("#tabela-itens");
  if (!ITENS.length) return (t.innerHTML = '<tr><td class="vazio">Sem itens. Rode a análise com IA ou importe a planilha do edital.</td></tr>');
  t.innerHTML = `<tr><th>Item</th><th>Ref.</th><th>Descrição</th><th>Und</th><th class="num">Quant.</th><th class="num">Preço edital</th><th class="num">Custo unit.</th><th class="num">Custo total</th><th>Método</th><th></th></tr>` +
    ITENS.map((i) => {
      const metodo = i.metodo_preco ? `<span class="selo ${esc(i.metodo_preco)}">${esc(ROTULO_METODO[i.metodo_preco] || i.metodo_preco)}${i.metodo_preco !== "manual" && i.metodo_preco !== "codigo" ? " " + pct(i.confianca * 100) : ""}</span>` : '<span class="selo sem">sem preço</span>';
      return `<tr class="clicavel" data-id="${i.id}">
        <td>${esc(i.item)}</td><td><small>${esc(i.fonte)} ${esc(i.codigo)}</small></td>
        <td>${esc(i.descricao)}${i.alertas.length ? `<br><small class="aviso">⚠ ${esc(i.alertas.join(" | "))}</small>` : ""}</td>
        <td>${esc(i.unidade)}</td><td class="num">${num(i.quantidade, 3)}</td><td class="num">${brl(i.preco_edital)}</td>
        <td class="num">${brl(i.custo_unitario)}</td><td class="num">${brl(i.custo_unitario == null ? null : i.custo_unitario * i.quantidade)}</td>
        <td>${metodo}</td><td>${i.confirmado ? '<span class="selo ok">✓</span>' : ""}</td></tr>`;
    }).join("");
  t.onclick = (ev) => {
    const tr = ev.target.closest("tr[data-id]");
    if (tr) abrirItem(ITENS.find((i) => i.id === Number(tr.dataset.id)));
  };
}

async function precificar() {
  const r = await ocupado("Casando itens com as bases de preço…", () => api(`/api/projetos/${PROJ.id}/precificar`, { method: "POST" }));
  if (!r) return;
  toast(`Por código: ${r.codigo} · Por similaridade: ${r.similaridade} · Por histórico: ${r.historico} · Sem preço: ${r.sem_preco} · Confirmados mantidos: ${r.mantidos}`);
  carregarItens();
}

async function importarItens(ev) {
  ev.preventDefault();
  const r = await ocupado("Importando planilha…", () => api(`/api/projetos/${PROJ.id}/itens/importar`, { method: "POST", body: new FormData(ev.target) }));
  if (r) { toast(`${r.importados} itens importados. Clique em “Precificar itens”.`); ev.target.reset(); carregarItens(); }
}

function abrirItem(item) {
  const dlg = $("#dlg-item");
  const form = $("#form-item");
  form.reset();
  $("#dlg-titulo").textContent = item ? `Item ${item.item || ""}` : "Novo item";
  for (const campo of ["item", "descricao", "unidade", "quantidade", "disciplina", "origem_quantidade", "fonte", "codigo", "custo_unitario"]) {
    form.elements.namedItem(campo).value = item?.[campo] ?? ""; // namedItem: "item" colide com o método elements.item()
  }
  $("#btn-excluir-item").hidden = !item;
  const extra = $("#dlg-extra");
  extra.innerHTML = "";
  if (item) {
    const refs = item.candidatos.filter((c) => c.fonte !== "HISTORICO");
    const hist = item.candidatos.find((c) => c.fonte === "HISTORICO");
    let html = "";
    if (item.fonte_edital || item.codigo_edital || item.preco_edital) html += `<p class="ajuda">No edital: ${esc(item.fonte_edital)} ${esc(item.codigo_edital)} ${item.preco_edital ? "· " + brl(item.preco_edital) : ""}</p>`;
    if (item.descricao_referencia) html += `<p class="ajuda">Referência atual: ${esc(item.descricao_referencia)}</p>`;
    if (refs.length) {
      html += `<div class="candidatos"><h3>Candidatos nas bases (clique para usar)</h3><table class="tabela"><tr><th>Fonte</th><th>Código</th><th>Descrição</th><th>Und</th><th class="num">Preço</th><th class="num">Score</th></tr>` +
        refs.map((c, n) => `<tr class="clicavel" data-cand="${n}"><td>${esc(c.fonte)}</td><td>${esc(c.codigo)}</td><td>${esc(c.descricao)}${c.motivo !== "descrição similar" ? `<br><small class="aviso">${esc(c.motivo)}</small>` : ""}</td><td>${esc(c.unidade)}</td><td class="num">${brl(c.preco)}</td><td class="num">${pct(c.score * 100)}</td></tr>`).join("") + "</table></div>";
    }
    if (hist) {
      html += `<div class="candidatos"><h3>Itens de orçamentos antigos usados na estimativa</h3><table class="tabela"><tr><th>Descrição</th><th>Und</th><th class="num">Custo</th><th>Origem</th><th class="num">Similaridade</th></tr>` +
        hist.vizinhos.map((v) => `<tr><td>${esc(v.descricao)}</td><td>${esc(v.unidade)}</td><td class="num">${brl(v.custo_unitario)}</td><td>${esc(v.origem)}</td><td class="num">${pct(v.similaridade * 100)}</td></tr>`).join("") + "</table></div>";
    }
    extra.innerHTML = html;
    extra.onclick = (ev) => {
      const tr = ev.target.closest("tr[data-cand]");
      if (!tr) return;
      const c = refs[Number(tr.dataset.cand)];
      form.elements.fonte.value = c.fonte;
      form.elements.codigo.value = c.codigo;
      form.elements.custo_unitario.value = c.preco ?? "";
      form.dataset.descRef = c.descricao;
      form.dataset.metodo = "similaridade";
    };
  }
  delete form.dataset.descRef;
  delete form.dataset.metodo;

  form.onsubmit = async (ev) => {
    ev.preventDefault();
    const acao = ev.submitter?.value;
    if (acao === "cancelar") return dlg.close();
    if (acao === "excluir") {
      if (confirm("Excluir este item?")) {
        await ocupado("Excluindo…", () => api(`/api/itens/${item.id}`, { method: "DELETE" }));
        dlg.close();
        carregarItens();
      }
      return;
    }
    const v = Object.fromEntries(new FormData(form));
    const dados = {
      item: v.item, descricao: v.descricao, unidade: v.unidade, quantidade: v.quantidade === "" ? 0 : Number(v.quantidade),
      disciplina: v.disciplina, origem_quantidade: v.origem_quantidade,
      custo_unitario: v.custo_unitario === "" ? null : Number(v.custo_unitario),
    };
    await ocupado("Salvando…", async () => {
      if (item) {
        const mudou = dados.custo_unitario !== item.custo_unitario || v.codigo !== item.codigo || v.fonte !== item.fonte;
        const patch = { ...dados, fonte: v.fonte, codigo: v.codigo, confirmado: true };
        if (!mudou) delete patch.custo_unitario; // confirmar sem trocar o método de preço
        if (form.dataset.descRef) patch.descricao_referencia = form.dataset.descRef;
        if (mudou && form.dataset.metodo) patch.metodo_preco = form.dataset.metodo;
        await api(`/api/itens/${item.id}`, { method: "PATCH", json: patch });
      } else {
        await api(`/api/projetos/${PROJ.id}/itens`, { method: "POST", json: dados });
      }
      dlg.close();
      carregarItens();
    });
  };
  dlg.showModal();
}

// ------------------------------------------------------------ BDI
const CAMPOS_BDI = [
  ["AC", "Administração central"], ["S", "Seguro"], ["G", "Garantia"], ["R", "Risco"], ["DF", "Despesas financeiras"],
  ["L", "Lucro"], ["PIS", "PIS"], ["COFINS", "COFINS"], ["ISS", "ISS (alíquota × % mão de obra)"], ["CPRB", "CPRB (só desonerado)"],
];

async function carregarBdi() {
  const r = await api(`/api/projetos/${PROJ.id}/bdi`);
  const p = r.parametros;
  const form = $("#form-bdi");
  form.innerHTML =
    `<label>Tipo de obra (faixas TCU)<select name="tipo_obra">${Object.entries(r.faixas_tcu).map(([k, f]) => `<option value="${k}" ${k === p.tipo_obra ? "selected" : ""}>${esc(f.nome)}</option>`).join("")}</select></label>` +
    CAMPOS_BDI.map(([k, rot]) => `<label>${rot} (%)<input name="${k}" type="number" step="0.01" value="${p[k] ?? 0}"></label>`).join("") +
    `<div><button class="primario">Salvar BDI</button> <button type="button" id="btn-bdi-medio">Usar valores médios do TCU</button></div>`;
  mostrarBdi(r);
  form.onsubmit = async (ev) => {
    ev.preventDefault();
    const v = Object.fromEntries(new FormData(form));
    for (const [k] of CAMPOS_BDI) v[k] = Number(v[k]);
    const res = await ocupado("Calculando…", () => api(`/api/projetos/${PROJ.id}/bdi`, { method: "PUT", json: v }));
    if (res) { mostrarBdi(res); toast(`BDI salvo: ${pct(res.bdi)}`); }
  };
  $("#btn-bdi-medio").onclick = () => {
    const f = r.faixas_tcu[form.tipo_obra.value];
    form.AC.value = f.AC[1]; form.R.value = f.R[1]; form.DF.value = f.DF[1]; form.L.value = f.L[1];
    form.S.value = (f.SG[1] / 2).toFixed(2); form.G.value = (f.SG[1] / 2).toFixed(2);
  };
}

function mostrarBdi(r) {
  $("#bdi-resultado").innerHTML = `<div class="kpis" style="margin-top:16px"><div class="kpi"><span>BDI calculado</span><strong>${pct(r.bdi)}</strong></div><div class="kpi"><span>Tributos (I)</span><strong>${pct(r.tributos)}</strong></div></div>` +
    (r.alertas.length ? r.alertas.map((a) => `<div class="ponto alto">${esc(a)}</div>`).join("") : '<div class="ponto baixo">Parcelas dentro das faixas de referência do TCU.</div>');
}

// ------------------------------------------------------------ resumo
async function carregarResumo() {
  const o = await api(`/api/projetos/${PROJ.id}/orcamento`);
  const n = (nivel) => o.alertas.filter((a) => a.nivel === nivel).length;
  $("#kpis").innerHTML = [
    ["Custo direto", brl(o.total_custo)], ["BDI", pct(o.bdi.bdi)], ["Preço total (c/ BDI)", brl(o.total_preco)],
    ["Itens", o.linhas.length], ["Itens sem preço", o.itens_sem_preco], ["Alertas críticos / altos", `${n("critico")} / ${n("alto")}`],
  ].map(([r, v]) => `<div class="kpi"><span>${r}</span><strong>${v}</strong></div>`).join("");
  const disc = Object.entries(o.por_disciplina);
  $("#por-disciplina").innerHTML = disc.length
    ? `<tr><th>Disciplina</th><th class="num">Preço</th><th class="num">%</th></tr>` + disc.map(([d, v]) => `<tr><td>${esc(d)}</td><td class="num">${brl(v)}</td><td class="num">${pct(o.total_preco ? (v / o.total_preco) * 100 : 0)}</td></tr>`).join("")
    : '<tr><td class="vazio">—</td></tr>';
  const a = o.curva_abc.filter((c) => c.classe === "A");
  $("#curva-a").innerHTML = a.length
    ? `<tr><th>Item</th><th>Descrição</th><th class="num">%</th><th class="num">Acum.</th></tr>` + a.map((c) => `<tr><td>${esc(c.item)}</td><td>${esc(c.descricao)}</td><td class="num">${pct(c.percentual)}</td><td class="num">${pct(c.acumulado)}</td></tr>`).join("")
    : '<tr><td class="vazio">—</td></tr>';
  const ordem = { critico: 0, alto: 1, medio: 2, baixo: 3 };
  const al = [...o.alertas].sort((x, y) => ordem[x.nivel] - ordem[y.nivel]);
  $("#alertas").innerHTML = al.length
    ? `<tr><th>Nível</th><th>Alerta</th><th>Ação sugerida</th></tr>` + al.map((x) => `<tr><td><span class="selo ${esc(x.nivel)}">${esc(x.nivel)}</span></td><td>${esc(x.mensagem)}</td><td>${esc(x.acao)}</td></tr>`).join("")
    : '<tr><td class="vazio">Nenhum alerta.</td></tr>';
}

// ------------------------------------------------------------ início
carregarStatus().catch(() => {});
rotear();

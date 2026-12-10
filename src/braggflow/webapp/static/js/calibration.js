// Aba Calibração: cada linha é um trecho enviado da aba Séries temporais ou
// Espectros (média, desvio e n de cada canal ou trilha, medidos pelo
// servidor) ao lado do valor de referência x que o usuário digita. O servidor
// tira a linha de base e ajusta a curva às médias (braggflow.calibration);
// a página só mostra o que ele devolve.

import { $, plotSeparators, setPlain, setText, showError } from "./core.js";
import { numberLocale, onLanguageChange, t } from "./i18n.js";
import { markProjectDirty } from "./projects.js";
import { PALETTE, plotFont } from "./series.js";

const FIT_DELAY_MS = 300;     // espera o fim da digitação
let fitTimer = null;
let fitRequest = 0;           // descarta respostas de um pedido já substituído
let result = null;            // última resposta de /api/calibration/fit

// As linhas da tabela e o que só ela edita (os campos da barra lateral
// guardam o resto)
let points = [];
let baselineIndex = 0;        // a linha marcada como base (vale com "Subtrair" ligado)
let curve = "";               // a chave da curva escolhida (canal ou trilha)

const fields = () => document.querySelectorAll("#tab-calib-sidebar [data-calib]");

// O que o projeto guarda desta aba (validado de novo pelo servidor)
export function calibrationOptions() {
  const opts = { points: points.map((p) => ({ ...p })), curve,
                 baseline: $("calib-baseline-on").checked && points.length ? baselineIndex : null };
  fields().forEach((el) => {
    opts[el.dataset.calib] = el.dataset.calib === "degree" ? Number(el.value) : el.value;
  });
  return opts;
}

export function applyCalibrationProject(project) {
  const c = project.calibration || {};
  fields().forEach((el) => {
    const v = c[el.dataset.calib];
    el.value = v === undefined || v === null ? (el.dataset.calib === "degree" ? "1" : "") : String(v);
  });
  points = (c.points || []).map((p) => ({ ...p }));
  curve = c.curve || "";
  $("calib-baseline-on").checked = c.baseline !== null && c.baseline !== undefined;
  baselineIndex = $("calib-baseline-on").checked ? c.baseline : 0;
  result = null;
  renderTable();
  requestFit();
}

export function resetCalibration() {
  clearTimeout(fitTimer);
  fitRequest++;
  result = null;
  points = [];
  baselineIndex = 0;
  curve = "";
  $("calib-baseline-on").checked = true;
  fields().forEach((el) => { el.value = el.dataset.calib === "degree" ? "1" : ""; });
  renderTable();
  render();
}

// Um trecho medido em outra aba vira uma linha; devolve o número dela
export function addCalibrationRow(row) {
  points.push({ x: null, ...row });
  changed({ table: true });
  return points.length;
}

export function openCalibTab() {
  render();     // desenhado com a aba escondida, o gráfico ficaria sem tamanho
}

export function fitNow() {
  clearTimeout(fitTimer);
  requestFit();
}

function changed({ table = false } = {}) {
  markProjectDirty();
  if (table) renderTable();
  clearTimeout(fitTimer);
  fitTimer = setTimeout(requestFit, FIT_DELAY_MS);
}

async function requestFit() {
  const pedido = ++fitRequest;
  if (!points.length) {
    result = null;
    render();
    return;
  }
  setText($("calib-status"), "calib.calculating");
  try {
    const resp = await fetch("/api/calibration/fit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(calibrationOptions()),
    });
    const data = await resp.json();
    if (pedido !== fitRequest) return;
    if (!resp.ok) throw new Error(data.error || t("calib.error"));
    result = data;
    curve = data.curve;
    render();
  } catch (err) {
    if (pedido !== fitRequest) return;
    result = null;
    render();
    showError(err.message);
  }
}

// ── Mostrar ──────────────────────────────────────────────────────────────────
const escapeHtml = (texto) => String(texto).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const vazio = (v) => v === null || v === undefined || !Number.isFinite(v);

// Coeficientes e médias com 6 algarismos significativos: o suficiente para
// copiar a equação sem que o arredondamento da tela mude a curva visivelmente
const fmtCoef = (v) => (vazio(v) ? "—" : v.toLocaleString(numberLocale(), { maximumSignificantDigits: 6 }));
// Médias absolutas (1550,2134 nm) precisam de casas, não de algarismos
const fmtLevel = (v) => (vazio(v) ? "—" : v.toLocaleString(numberLocale(), { maximumFractionDigits: 4 }));
// R² perto de 1 só se distingue com casas: 0,999873
const fmtR2 = (v) => (vazio(v) ? "—"
  : v.toLocaleString(numberLocale(), { minimumFractionDigits: 6, maximumFractionDigits: 6 }));
// O x digitado volta como foi escrito; o que veio do projeto, no idioma da tela
const fmtX = (v) => (v === null || v === undefined ? ""
  : typeof v === "number" ? v.toLocaleString(numberLocale(), { maximumFractionDigits: 10, useGrouping: false }) : v);

const curveName = () => result?.curves.find((c) => c.key === result.curve)?.name || "y";

// Nome e unidade dos eixos: os campos; sem nome, o da curva escolhida
function axes() {
  const o = calibrationOptions();
  const base = result?.baseline !== null && result?.baseline !== undefined;
  return {
    x: o.x_label.trim() || "x", xUnit: o.x_unit.trim(),
    y: o.y_label.trim() || `${base ? "Δ" : ""}${curveName()}`, yUnit: result?.unit || "",
  };
}

const withUnit = (nome, unidade) => (unidade ? `${nome} (${unidade})` : nome);
const REASONS = { no_x: "calib.reason.noX", no_curve: "calib.reason.noCurve" };
const POWERS = ["", "", "²", "³"];

// Unidade do coeficiente de x^k: unidade de y / (unidade de x)^k
function coefUnit(k, a) {
  if (!a.yUnit && !a.xUnit) return "—";
  if (k === 0) return a.yUnit || "—";
  // Sem unidade, [x] é "a unidade de x", a notação usual de grandeza entre colchetes
  return `${a.yUnit || "1"}/${a.xUnit || `[${a.x}]`}${POWERS[k]}`;
}

function termName(k, degree, a) {
  if (k === 0) return t("calib.intercept");
  if (k === 1 && degree === 1) return t("calib.slope");
  return `${a.x}${POWERS[k]}`;
}

function equation(fit, a) {
  const partes = fit.coefficients.map(({ power, value }, i) => {
    const sinal = i === 0 ? (value < 0 ? "−" : "") : (value < 0 ? " − " : " + ");
    const termo = power === 0 ? "" : ` · ${a.x}${POWERS[power]}`;
    return `${sinal}${fmtCoef(Math.abs(value))}${termo}`;
  });
  return `${a.y} = ${partes.join("")}`;
}

function rowSource(p) {
  if (p.source === "manual") return t("calib.manualRow");
  return p.label || t(p.source === "series" ? "tabs.series" : "tabs.spectra");
}

// A estrutura da tabela: só quando as linhas mudam (o x em edição não perde o foco)
function renderTable() {
  const corpo = $("calib-rows");
  corpo.innerHTML = "";
  points.forEach((p, i) => {
    const tr = corpo.insertRow();
    tr.dataset.index = i;
    const manual = p.source === "manual";
    tr.innerHTML =
      `<td><input type="radio" name="calib-base" class="calib-base" value="${i}" aria-label="${escapeHtml(t("calib.baseAria", { n: i + 1 }))}"></td>`
      + `<td><input type="text" class="calib-x" inputmode="decimal" autocomplete="off" aria-label="${escapeHtml(t("calib.xAria", { n: i + 1 }))}"></td>`
      + `<td class="calib-source"></td>`
      + (manual ? `<td><input type="text" class="calib-manual-y" inputmode="decimal" autocomplete="off" aria-label="${escapeHtml(t("calib.yAria", { n: i + 1 }))}"></td>`
                : `<td class="calib-mean"></td>`)
      + `<td class="calib-std"></td><td class="calib-n"></td><td class="calib-y"></td><td class="calib-residual"></td>`
      + `<td><button type="button" class="calib-remove btn-link" aria-label="${escapeHtml(t("calib.removeAria", { n: i + 1 }))}" title="${escapeHtml(t("calib.remove"))}">×</button></td>`;
    tr.querySelector(".calib-x").value = fmtX(p.x);
    tr.querySelector(".calib-base").checked = i === baselineIndex;
    setPlain(tr.querySelector(".calib-source"), rowSource(p));
    if (manual) tr.querySelector(".calib-manual-y").value = fmtX(p.manual_y);
  });
  $("calib-table").classList.toggle("hidden", !points.length);
  $("calib-empty").classList.toggle("hidden", points.length > 0);
  syncBaselineColumn();
  fillRows();
}

function syncBaselineColumn() {
  $("calib-table").classList.toggle("no-baseline", !$("calib-baseline-on").checked);
}

// Os valores que o servidor devolveu, nas células de cada linha
function fillRows() {
  const linhas = result?.rows || [];
  document.querySelectorAll("#calib-rows tr").forEach((tr) => {
    const i = Number(tr.dataset.index);
    const r = linhas.length === points.length ? linhas[i] : null;
    const cel = (classe, texto) => { const td = tr.querySelector(classe); if (td) setPlain(td, texto); };
    cel(".calib-mean", fmtLevel(r?.y_raw));
    cel(".calib-std", fmtCoef(r?.std));
    cel(".calib-n", r?.n ?? "—");
    cel(".calib-y", fmtCoef(r?.y));
    cel(".calib-residual", fmtCoef(r?.residual));
    tr.classList.toggle("calib-unused", Boolean(r && !r.used));
    tr.title = r?.reason ? t(REASONS[r.reason]) : "";
  });
  const a = axes();
  setPlain($("calib-th-y"), t("calib.col.yFit", { unit: a.yUnit ? ` (${a.yUnit})` : "" }));
  setPlain($("calib-th-mean"), t("calib.col.mean", { unit: a.yUnit ? ` (${a.yUnit})` : "" }));
  setPlain($("calib-th-x"), withUnit(t("calib.col.x"), a.xUnit));
}

function renderCurveSelect() {
  const sel = $("calib-curve");
  const curvas = result?.curves || [];
  sel.innerHTML = "";
  curvas.forEach((c) => sel.add(new Option(c.name, c.key)));
  sel.value = result?.curve || "";
  sel.disabled = curvas.length < 2;
}

function renderResult(a) {
  const box = $("calib-result");
  const fit = result?.fit;
  $("calib-result-card").classList.toggle("hidden", !fit);
  if (!fit) { box.innerHTML = ""; return; }
  const linhas = fit.coefficients.map((c) => `<tr><td>${escapeHtml(termName(c.power, fit.degree, a))}</td>`
    + `<td>${fmtCoef(c.value)}</td><td>${fmtCoef(c.stderr)}</td><td>${escapeHtml(coefUnit(c.power, a))}</td></tr>`).join("");
  const medidas = [
    ["R²", fmtR2(fit.r2)],
    [t("calib.r2Adjusted"), fmtR2(fit.r2_adjusted)],
    [t("calib.residualStd"), `${fmtCoef(fit.residual_std)}${a.yUnit ? " " + escapeHtml(a.yUnit) : ""}`],
    [t("calib.points"), String(fit.n)],
  ].map(([nome, valor]) => `<div class="calib-measure"><span>${escapeHtml(nome)}</span><strong>${valor}</strong></div>`).join("");
  box.innerHTML =
    `<div class="calib-equation" id="calib-equation">${escapeHtml(equation(fit, a))}</div>`
    + `<div class="calib-measures">${medidas}</div>`
    + `<div class="table-wrap"><table class="data-table" id="calib-coefficients"><thead><tr>`
    + `<th>${t("calib.col.term")}</th><th>${t("calib.col.value")}</th><th>${t("calib.col.stderr")}</th><th>${t("calib.col.unit")}</th>`
    + `</tr></thead><tbody>${linhas}</tbody></table></div>`;
}

function renderStatus() {
  const el = $("calib-status");
  if (!points.length) { setText(el, "calib.statusStart"); return; }
  if (!result) return;
  if (result.fit) {
    const partes = [t("calib.statusFit", { n: result.fit.n, total: points.length })];
    if (result.baseline_value !== null) {
      partes.push(t("calib.statusBaseline", { n: result.baseline + 1, value: fmtLevel(result.baseline_value),
                                              unit: result.unit ? ` ${result.unit}` : "" }));
    }
    setPlain(el, partes.join(" · "));
  } else {
    // Sem nenhum x digitado, o que falta é o x, não o grau
    const semX = result.rows.every((r) => r.reason === "no_x");
    if (semX) setText(el, "calib.needsX");
    else setPlain(el, result.message || t("calib.error"));
  }
}

function renderPlot(a) {
  const gd = $("calib-plot");
  const linhas = (result?.rows || []).filter((r) => r.used);
  if (!linhas.length) { Plotly.purge(gd); gd.classList.add("hidden"); return; }
  gd.classList.remove("hidden");
  const temDesvio = linhas.some((r) => !vazio(r.std));
  const traces = [{
    x: linhas.map((r) => r.x), y: linhas.map((r) => r.y),
    name: t("calib.data"), mode: "markers", type: "scatter",
    marker: { size: 8, color: PALETTE[0] },
    error_y: { type: "data", array: linhas.map((r) => r.std ?? 0), visible: temDesvio, color: PALETTE[0], thickness: 1 },
    hovertemplate: "%{x}, %{y}<extra></extra>",
  }];
  if (result.fit_curve) {
    traces.push({
      x: result.fit_curve.x, y: result.fit_curve.y, name: t("calib.fitLegend"), mode: "lines", type: "scatter",
      line: { color: PALETTE[2], width: 2 }, hoverinfo: "skip",
    });
  }
  Plotly.react(gd, traces, {
    separators: plotSeparators(),
    margin: { l: 70, r: 20, t: 30, b: 50 },
    font: { family: plotFont(), size: 12.5, color: "#16212e" },
    xaxis: { title: withUnit(a.x, a.xUnit), gridcolor: "#eceff3", zeroline: false },
    yaxis: { title: withUnit(a.y, a.yUnit), gridcolor: "#eceff3", zeroline: false },
    legend: { orientation: "h", y: 1.1 },
    hovermode: "closest",
    paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
  }, { responsive: true, displayModeBar: false });
}

function render() {
  renderStatus();
  renderCurveSelect();
  fillRows();
  if ($("tab-calib-main").classList.contains("hidden")) return;   // openCalibTab desenha
  const a = axes();
  renderPlot(a);
  renderResult(a);
}

// ── Ligações ─────────────────────────────────────────────────────────────────
$("tab-calib-sidebar").addEventListener("input", (e) => {
  if (!e.target.matches("[data-calib]")) return;
  markProjectDirty();
  clearTimeout(fitTimer);
  // Nomes e unidades só rotulam: redesenha sem pedir o ajuste de novo
  if (e.target.dataset.calib === "degree") fitTimer = setTimeout(requestFit, FIT_DELAY_MS);
  else render();
});

$("calib-rows").addEventListener("input", (e) => {
  const i = Number(e.target.closest("tr")?.dataset.index);
  if (!Number.isInteger(i)) return;
  if (e.target.matches(".calib-x")) points[i].x = e.target.value.trim() || null;
  else if (e.target.matches(".calib-manual-y")) points[i].manual_y = e.target.value.trim() || null;
  else return;
  changed();
});

// Enter no x vai para o x da linha seguinte: digitar uma coluna de referências
// sem passar pela base, pelo trecho e pelo botão de remover
$("calib-rows").addEventListener("keydown", (e) => {
  if (e.key !== "Enter" || !e.target.matches(".calib-x, .calib-manual-y")) return;
  e.preventDefault();
  const proxima = e.target.closest("tr").nextElementSibling;
  proxima?.querySelector(`.${e.target.classList[0]}`)?.focus();
});

$("calib-rows").addEventListener("change", (e) => {
  if (!e.target.matches(".calib-base")) return;
  baselineIndex = Number(e.target.value);
  changed();
});

$("calib-rows").addEventListener("click", (e) => {
  if (!e.target.closest(".calib-remove")) return;
  const i = Number(e.target.closest("tr").dataset.index);
  points.splice(i, 1);
  if (i < baselineIndex) baselineIndex--;
  else if (i === baselineIndex) baselineIndex = 0;
  result = null;
  changed({ table: true });
});

$("calib-baseline-on").addEventListener("change", () => { syncBaselineColumn(); changed(); });
$("calib-curve").addEventListener("change", (e) => { curve = e.target.value; changed(); });
$("btn-calib-add").addEventListener("click", () => {
  addCalibrationRow({ source: "manual", manual_y: null, curves: [] });
  document.querySelector("#calib-rows tr:last-child .calib-x")?.focus();
});

onLanguageChange(() => { renderTable(); render(); if (points.length) requestFit(); });

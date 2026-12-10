// Aba Calibração: o usuário cola pares (x, y) e o servidor ajusta a curva
// (braggflow.calibration). A página só mostra o que o servidor leu e calculou:
// a tabela das linhas coladas, o gráfico, os coeficientes e o R².

import { $, plotSeparators, setPlain, setText, showError } from "./core.js";
import { numberLocale, onLanguageChange, t } from "./i18n.js";
import { markProjectDirty } from "./projects.js";
import { PALETTE, plotFont } from "./series.js";

const FIT_DELAY_MS = 300;     // espera o fim da digitação ou da colagem
let fitTimer = null;
let fitRequest = 0;           // descarta respostas de um texto já substituído
let result = null;            // última resposta de /api/calibration/fit

const fields = () => document.querySelectorAll("#tab-calib-sidebar [data-calib]");

// O que o projeto guarda desta aba (validado de novo pelo servidor)
export function calibrationOptions() {
  const opts = {};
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
  requestFit();
}

export function resetCalibration() {
  clearTimeout(fitTimer);
  fitRequest++;
  result = null;
  fields().forEach((el) => { el.value = el.dataset.calib === "degree" ? "1" : ""; });
  render();
}

export function openCalibTab() {
  render();     // desenhado com a aba escondida, o gráfico ficaria sem tamanho
}

export function fitNow() {
  clearTimeout(fitTimer);
  requestFit();
}

async function requestFit() {
  const pedido = ++fitRequest;
  const opts = calibrationOptions();
  if (!opts.text.trim()) {
    result = null;
    render();
    return;
  }
  setText($("calib-status"), "calib.calculating");
  try {
    const resp = await fetch("/api/calibration/fit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(opts),
    });
    const data = await resp.json();
    if (pedido !== fitRequest) return;
    if (!resp.ok) throw new Error(data.error || t("calib.error"));
    result = data;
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

// Coeficientes com 6 algarismos significativos: o suficiente para copiar a
// equação sem que o arredondamento da tela mude a curva visivelmente
const fmtCoef = (v) => (v === null || v === undefined || !Number.isFinite(v) ? "—"
  : v.toLocaleString(numberLocale(), { maximumSignificantDigits: 6 }));
const fmtValue = (v) => (v === null || v === undefined ? "—"
  : v.toLocaleString(numberLocale(), { maximumSignificantDigits: 10 }));
// R² perto de 1 só se distingue com casas: 0,999873
const fmtR2 = (v) => (v === null || v === undefined ? "—"
  : v.toLocaleString(numberLocale(), { minimumFractionDigits: 6, maximumFractionDigits: 6 }));

// Nome e unidade dos eixos: os campos; vazios, o cabeçalho colado
function axes() {
  const o = calibrationOptions();
  const cab = result?.table.header || [];
  return {
    x: o.x_label.trim() || cab[0] || "x", xUnit: o.x_unit.trim(),
    y: o.y_label.trim() || cab[1] || "y", yUnit: o.y_unit.trim(),
  };
}

const withUnit = (nome, unidade) => (unidade ? `${nome} (${unidade})` : nome);
const POWERS = ["", "", "²", "³"];

// Unidade do coeficiente de x^k: unidade de y / (unidade de x)^k
function coefUnit(k, a) {
  if (!a.yUnit && !a.xUnit) return "—";
  if (k === 0) return a.yUnit || "—";
  return `${a.yUnit || "1"}/${a.xUnit || "1"}${POWERS[k]}`;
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

function renderResult(a) {
  const box = $("calib-result");
  const fit = result?.fit;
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

function renderTable(a) {
  const tabela = $("calib-table");
  const linhas = result?.table.rows || [];
  if (!linhas.length) { tabela.innerHTML = ""; return; }
  const corpo = linhas.map((r) => `<tr class="${r.used ? "" : "calib-unused"}">`
    + `<td>${r.line}</td>`
    + `<td>${r.used ? t("calib.used") : escapeHtml(t("calib.notUsed", { text: r.text.replace(/\t/g, " ⇥ ") }))}</td>`
    + `<td>${fmtValue(r.x)}</td><td>${fmtValue(r.y)}</td>`
    + `<td>${fmtCoef(r.fitted)}</td><td>${fmtCoef(r.residual)}</td></tr>`).join("");
  tabela.innerHTML = `<thead><tr><th>${t("calib.col.line")}</th><th>${t("calib.col.status")}</th>`
    + `<th>${escapeHtml(withUnit(a.x, a.xUnit))}</th><th>${escapeHtml(withUnit(a.y, a.yUnit))}</th>`
    + `<th>${t("calib.col.fitted")}</th><th>${t("calib.col.residual")}</th></tr></thead><tbody>${corpo}</tbody>`;
}

function renderStatus() {
  const el = $("calib-status");
  if (!result) { setText(el, "calib.statusStart"); return; }
  const { table, fit, message } = result;
  const partes = [];
  if (fit) {
    partes.push(t("calib.statusFit", { n: fit.n, total: table.rows.length }));
  } else if (message) {
    partes.push(message);
  } else {
    partes.push(t("calib.noRows"));
  }
  if (table.header) partes.push(t("calib.headerRead", { names: table.header.join(" · ") }));
  if (table.columns > 2) partes.push(t("calib.extraColumns", { n: table.columns }));
  setPlain(el, partes.join(" · "));
}

function renderPlot(a) {
  const gd = $("calib-plot");
  const linhas = (result?.table.rows || []).filter((r) => r.used);
  if (!linhas.length) { Plotly.purge(gd); gd.classList.add("hidden"); return; }
  gd.classList.remove("hidden");
  const traces = [{
    x: linhas.map((r) => r.x), y: linhas.map((r) => r.y),
    text: linhas.map((r) => t("calib.lineN", { n: r.line })),
    name: t("calib.data"), mode: "markers", type: "scatter",
    marker: { size: 8, color: PALETTE[0] },
    hovertemplate: "%{text}<br>%{x}, %{y}<extra></extra>",
  }];
  if (result.curve) {
    traces.push({
      x: result.curve.x, y: result.curve.y, name: t("calib.fitLegend"), mode: "lines", type: "scatter",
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
  if ($("tab-calib-main").classList.contains("hidden")) return;   // openCalibTab desenha
  const a = axes();
  renderStatus();
  renderPlot(a);
  renderResult(a);
  renderTable(a);
}

// ── Ligações ─────────────────────────────────────────────────────────────────
$("tab-calib-sidebar").addEventListener("input", (e) => {
  if (!e.target.matches("[data-calib]")) return;
  markProjectDirty();
  clearTimeout(fitTimer);
  // Nomes e unidades só rotulam: redesenha sem pedir o ajuste de novo
  if (["text", "degree"].includes(e.target.dataset.calib)) fitTimer = setTimeout(requestFit, FIT_DELAY_MS);
  else render();
});
onLanguageChange(() => { render(); if (result) requestFit(); });   // mensagens do servidor no novo idioma

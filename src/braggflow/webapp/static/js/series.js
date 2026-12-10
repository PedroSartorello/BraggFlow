// Aba Séries temporais: opções de processamento, sensores, setups, lista
// de arquivos, gráfico, processamento (um, em lote ou juntos) e concatenação.

import {
  $, appendReadoutNote, checkFields, fmtNum, fmtSig, hintHtml, markStale, plotSeparators, setBusy,
  hideProgress, saveBlob, setPlain, setReadout, setText, showError, showFixField, showProgress, syncCardStyles,
} from "./core.js";
import { onLanguageChange, t } from "./i18n.js";
import { baseName, fileKind, projectSeriesPaths, seriesOrder, seriesState, seriesStateFor, shared, shortName } from "./state.js";
import { addSpectraToProject, renderSpectraFiles } from "./spectra.js";
import { collectMarkerTimes, markerLayout, moveMarker, onPlotClick } from "./viz.js";
import { numeroOuTraco, resetAnalysis, scheduleAnalysis } from "./analysis.js";
import { switchTab } from "./tabs.js";
import { addCalibrationRow } from "./calibration.js";
import { addFileToProject, fileRow, markProjectDirty, renderEmptyFiles, renderFilePicker } from "./projects.js";

// ── Coleta das opções do formulário ─────────────────────────────────────────
export function collectSensors() {
  return Array.from(document.querySelectorAll(".sensor-row")).map((row) => ({
    channel: row.dataset.channel,
    name: row.querySelector(".sensor-name").value.trim(),
    nominal_wavelength: row.dataset.nominal || null,
    band_min: row.querySelector(".sensor-band-min").value,
    band_max: row.querySelector(".sensor-band-max").value,
    temp_sensitivity: row.querySelector(".sensor-kt").value,
    hidden: row.dataset.hidden === "1",
  }));
}

// ── Colunas ocultas: ficam num grupo recolhido no fim do cartão Sensores ────
const visibleSensorRows = () => [...document.querySelectorAll("#sensor-list > .sensor-row")];

function setSensorHidden(row, oculto) {
  row.dataset.hidden = oculto ? "1" : "0";
  row.classList.toggle("is-hidden", oculto);
  labelHideButton(row);
  const destino = oculto ? $("hidden-sensor-list") : $("sensor-list");
  if (destino && row.parentElement !== destino) {
    if (oculto) destino.appendChild(row);
    else $("sensor-list").insertBefore(row, $("hidden-sensors"));
  }
  updateHiddenSummary();
}

function labelHideButton(row) {
  const oculto = row.dataset.hidden === "1";
  const botao = row.querySelector(".sensor-hide");
  botao.textContent = t(oculto ? "sensors.show" : "sensors.hide");
  botao.title = t(oculto ? "sensors.showTitle" : "sensors.hideTitle");
}

function updateHiddenSummary() {
  const grupo = $("hidden-sensors");
  if (!grupo) return;
  const n = grupo.querySelectorAll(".sensor-row").length;
  grupo.classList.toggle("hidden", n === 0);
  grupo.querySelector("summary").textContent = t("sensors.hiddenCount", { n });
}

export function collectProcessing() {
  const options = {};
  document.querySelectorAll("#tab-series-sidebar [data-opt]").forEach((el) => {
    const value = el.type === "checkbox" ? el.checked : el.value;
    const [section, key] = el.dataset.opt.split(".");
    if (key === undefined) options[section] = value;
    else (options[section] ??= {})[key] = value;
  });
  return options;
}

// Etapas e valores como vêm na página: o ponto de partida de um projeto novo
export function resetProcessing() {
  document.querySelectorAll("#tab-series-sidebar [data-opt]").forEach((el) => {
    if (el.type === "checkbox") el.checked = el.defaultChecked;
    else if (el.tagName === "SELECT") {
      const padrao = [...el.options].find((o) => o.defaultSelected) || el.options[0];
      el.value = padrao ? padrao.value : "";
    } else el.value = el.defaultValue;
  });
  syncCardStyles();
  renderFileInfo();
}

export function applyProcessing(processing) {
  if (!processing) return;
  document.querySelectorAll("#tab-series-sidebar [data-opt]").forEach((el) => {
    const [section, key] = el.dataset.opt.split(".");
    const value = key === undefined ? processing[section] : processing[section]?.[key];
    if (value === undefined) return;
    if (el.type === "checkbox") el.checked = Boolean(value);
    else el.value = value ?? "";
  });
  syncCardStyles();
  renderFileInfo();          // a duração e a fs seguem "Tempo no arquivo"
}

function collectOptions() {
  const opts = {
    project: $("project-name").value.trim(),   // pasta dos CSVs processados
    file: $("file-select").value,
    sensors: collectSensors(),
    setup_name: $("setup-select").value,
    ...collectProcessing(),
    include_raw: $("show-raw").checked,       // preferência de quem olha, não do projeto
  };
  // Com a concatenação aberta, os arquivos marcados são um sinal só: tudo
  // (processar, baixar, medir, escolher o filtro) vale para a junção
  if (joining()) opts.files = concatFiles();
  return opts;
}

// ── Plot ─────────────────────────────────────────────────────────────────────
// Mesma fonte da interface (token --font do CSS)
export const plotFont = () =>
  getComputedStyle(document.documentElement).getPropertyValue("--font").trim() || "sans-serif";
// O "responsive" do Plotly só reage à janela. Quando o quadro do gráfico muda
// por outro motivo (tabela de picos, detalhes do status, cartões que abrem e
// fecham), o desenho ficava com a altura antiga e o eixo X era cortado.
const plotResizer = new ResizeObserver((entries) => {
  entries.forEach(({ target, contentRect }) => {
    if (!target.data || !contentRect.width || !contentRect.height) return;  // vazio ou escondido
    const layout = target._fullLayout;
    if (layout && Math.abs(layout.height - contentRect.height) < 1
        && Math.abs(layout.width - contentRect.width) < 1) return;
    Plotly.Plots.resize(target).catch(() => {});
  });
});
["plot", "spectra-plot", "evolution-plot", "calib-plot"].forEach((id) => plotResizer.observe($(id)));
export const PALETTE = ["#000000", "#800000", "#003366", "#2E8B57", "#8B008B",
                 "#B8860B", "#4B0082", "#006400", "#8B0000", "#00008B"];

// ── Gráfico: disposição, valores relativos e medição de trechos ─────────────
const PLOT_VIEW_KEY = "braggflow.plotView";
let lastPlotData = null;      // último resultado mostrado (redesenha sem reprocessar)
let lastPlotOptions = null;   // opções que geraram esse resultado
let selection = null;         // {start, end} do trecho medido
let statsRequest = 0;
let lastStats = null;

const plotLayout = () => document.querySelector('input[name="plot-layout"]:checked')?.value || "separate";
export const plotTool = () => document.querySelector('input[name="plot-tool"]:checked')?.value || "zoom";
export const plotRelative = () => $("plot-relative").checked;
// Opções que geraram o gráfico atual (a medição e as estatísticas usam as mesmas)
export const currentPlotOptions = () => lastPlotOptions;

try {
  const salvo = JSON.parse(localStorage.getItem(PLOT_VIEW_KEY) || "{}");
  if (salvo.layout) document.querySelector(`input[name="plot-layout"][value="${salvo.layout}"]`)?.click();
  $("plot-relative").checked = Boolean(salvo.relative);
} catch { /* sem armazenamento */ }

function rememberPlotView() {
  try {
    localStorage.setItem(PLOT_VIEW_KEY, JSON.stringify({ layout: plotLayout(), relative: plotRelative() }));
  } catch { /* sem armazenamento */ }
}

// Primeiro valor válido de cada canal processado: a origem do "relativo ao início"
function channelOrigins(data) {
  const origem = {};
  data.channels.forEach((ch) => {
    origem[ch] = plotRelative() ? (data.signals[ch].find((v) => v !== null && Number.isFinite(v)) ?? 0) : 0;
  });
  return origem;
}

const shift = (values, offset) => (offset ? values.map((v) => (v === null ? null : v - offset)) : values);

// Escala y pelo processado: os picos do bruto (justamente o que o
// processamento tira) não podem achatar a curva que interessa
function yRange(series) {
  let lo = Infinity, hi = -Infinity;
  series.forEach((values) => values.forEach((v) => {
    if (v !== null && Number.isFinite(v)) { if (v < lo) lo = v; if (v > hi) hi = v; }
  }));
  if (!Number.isFinite(lo)) return undefined;
  const folga = (hi - lo) * 0.08 || Math.max(Math.abs(hi) * 1e-6, 1e-6);
  return [lo - folga, hi + folga];
}

// Faixa do trecho medido, junto com as marcações
export function plotDecorations() {
  const { shapes, annotations } = markerLayout();
  if (selection) {
    shapes.unshift({
      type: "rect", xref: "x", yref: "paper", x0: selection.start, x1: selection.end, y0: 0, y1: 1,
      fillcolor: "rgba(31, 111, 178, 0.10)", line: { width: 0 }, layer: "below",
    });
  }
  return { shapes, annotations };
}

function renderPlot(data) {
  lastPlotData = data;
  const unit = Object.values(data.units || {})[0] || "nm";
  const grandeza = data.quantity === "wavelength_shift" || plotRelative() ? "Δλ" : "λ";
  const separado = plotLayout() === "separate" && data.channels.length > 1;
  const origem = channelOrigins(data);
  const eixos = (i) => (separado ? { xaxis: `x${i + 1}`, yaxis: `y${i + 1}` } : {});
  const traces = [];

  if (data.raw) {
    data.channels.forEach((ch, i) => {
      traces.push({
        x: data.raw.time, y: shift(data.raw.signals[ch], origem[ch]),
        name: t("plot.rawTrace", { ch }), mode: "lines", legendgroup: ch, showlegend: !separado,
        line: { color: PALETTE[i % PALETTE.length], width: 1 },
        opacity: 0.3, ...eixos(i),
      });
    });
  }

  data.channels.forEach((ch, i) => {
    traces.push({
      x: data.time, y: shift(data.signals[ch], origem[ch]),
      name: ch, mode: "lines", legendgroup: ch, showlegend: !separado,
      line: { color: PALETTE[i % PALETTE.length], width: 1.5 },
      ...eixos(i),
    });
  });

  const eixo = { gridcolor: "#eceff3", zerolinecolor: "#e2e7ee", exponentformat: "e", automargin: true };
  const layout = {
    ...plotDecorations(),
    separators: plotSeparators(),       // 1.551,45 em português, 1,551.45 em inglês
    margin: { l: 60, r: 20, t: separado ? 14 : 30, b: 45 },
    font: { family: plotFont(), size: 12.5, color: "#16212e" },
    hovermode: "x unified",
    legend: { orientation: "h", y: 1.08 },
    dragmode: { select: "select", mark: false }[plotTool()] ?? "zoom",
    selectdirection: "h",
    paper_bgcolor: "rgba(0,0,0,0)",
    plot_bgcolor: "rgba(0,0,0,0)",
  };
  if (separado) {
    const n = data.channels.length;
    layout.grid = { rows: n, columns: 1, pattern: "independent", roworder: "top to bottom", ygap: 0.12 };
    data.channels.forEach((ch, i) => {
      const sufixo = i ? String(i + 1) : "";
      layout[`xaxis${sufixo}`] = {
        ...eixo, matches: i ? "x" : undefined, showticklabels: i === n - 1,
        title: i === n - 1 ? t("plot.timeAxis") : undefined,
      };
      layout[`yaxis${sufixo}`] = {
        ...eixo, title: { text: `${ch}<br><span style="font-size:11px">${grandeza} (${unit})</span>`, font: { size: 12 } },
        range: yRange([shift(data.signals[ch], origem[ch])]),
      };
    });
  } else {
    layout.xaxis = { ...eixo, title: t("plot.timeAxis") };
    layout.yaxis = { ...eixo, title: `${grandeza} (${unit})`,
                     range: yRange(data.channels.map((ch) => shift(data.signals[ch], origem[ch]))) };
  }

  Plotly.react($("plot"), traces, layout, { responsive: true, displayModeBar: false });

  const gd = $("plot");             // o purge de um projeto anterior tira os eventos
  ["plotly_click", "plotly_doubleclick", "plotly_selected"].forEach((ev) => gd.removeAllListeners?.(ev));
  // Só a ferramenta Marcar cria marcações: um clique ao dar zoom não marca nada
  // O instante vem da posição do clique, não do ponto do hover (que atrasa
  // quando o mouse anda rápido e marcava o lugar anterior)
  gd.on("plotly_click", (event) => {
    if (plotTool() !== "mark") return;
    const t = event?.event ? markerNear(event.event)?.t : undefined;
    onPlotClick(Number.isFinite(t) ? { points: [{ x: t }] } : event);
  });
  gd.on("plotly_doubleclick", () => clearTimeout(shared.markerClickTimer));
  gd.on("plotly_selected", onPlotSelected);
}

// ── Arrastar marcações (ferramenta Marcar) ───────────────────────────────────
// Feito aqui, e não com as "shapes editáveis" do Plotly: com um painel por
// canal, as áreas de arraste dos outros painéis ficam por cima da linha.
const MARKER_GRAB_PX = 6;
let markerDrag = null;   // {indice, forma, t}

// Instante (s) sob o ponteiro e a marcação mais perto dele, em pixels
function markerNear(event) {
  const gd = $("plot");
  const xa = gd._fullLayout?.xaxis;
  if (!xa) return null;
  const px = event.clientX - gd.getBoundingClientRect().left - xa._offset;
  if (px < 0 || px > xa._length) return null;
  const t = xa.p2l(px);
  let melhor = null;
  collectMarkerTimes().forEach((tm, indice) => {
    const dist = Math.abs(xa.l2p(tm) - px);
    if (dist <= MARKER_GRAB_PX && (!melhor || dist < melhor.dist)) melhor = { indice, dist };
  });
  return { t, alvo: melhor };
}

$("plot").addEventListener("mousedown", (event) => {
  if (plotTool() !== "mark" || event.button !== 0) return;
  const perto = markerNear(event);
  if (!perto?.alvo) return;
  event.stopPropagation();          // nem zoom, nem clique (que criaria outra marcação)
  event.preventDefault();
  markerDrag = { indice: perto.alvo.indice, forma: perto.alvo.indice + (selection ? 1 : 0), t: perto.t };
}, true);

window.addEventListener("mousemove", (event) => {
  const gd = $("plot");
  if (markerDrag) {
    const perto = markerNear(event);
    if (!perto) return;
    markerDrag.t = perto.t;
    Plotly.relayout(gd, { [`shapes[${markerDrag.forma}].x0`]: perto.t, [`shapes[${markerDrag.forma}].x1`]: perto.t });
    return;
  }
  if (plotTool() === "mark" && gd.contains(event.target)) {
    gd.classList.toggle("near-marker", Boolean(markerNear(event)?.alvo));
  }
});

window.addEventListener("mouseup", () => {
  if (!markerDrag) return;
  const { indice, t } = markerDrag;
  markerDrag = null;
  moveMarker(indice, t);
});

function onPlotSelected(event) {
  const chave = Object.keys(event?.range || {}).find((k) => k.startsWith("x"));
  if (!chave) return;                       // clique sem arrastar
  const [a, b] = event.range[chave];
  Plotly.relayout($("plot"), { selections: [] });   // a faixa própria substitui o retângulo do Plotly
  selectRange(Math.min(a, b), Math.max(a, b));
}

function selectRange(start, end) {
  selection = { start, end };
  Plotly.relayout($("plot"), plotDecorations());
  measureSelection();
}

// ``redraw: false`` quando o gráfico vai ser redesenhado ou apagado em seguida
// (outro arquivo, outro projeto): um relayout no meio disso quebra o Plotly
export function clearSelection({ redraw = true } = {}) {
  const tinha = selection !== null;
  selection = null;
  lastStats = null;
  statsRequest++;
  $("selection-panel").classList.add("hidden");
  if (tinha && redraw && $("plot").data) Plotly.relayout($("plot"), plotDecorations());
}

const fmtStat = fmtSig;

// [chave do título, valor]; o título sai no idioma de quando a tabela é desenhada
const STAT_COLUNAS = [
  ["selection.col.channel", (l) => l.channel],
  ["selection.col.mean", (l) => fmtStat(l.mean)],
  ["selection.col.std", (l) => fmtStat(l.std)],
  ["selection.col.min", (l) => fmtStat(l.min)],
  ["selection.col.max", (l) => fmtStat(l.max)],
  ["selection.col.peakToPeak", (l) => fmtStat(l.peak_to_peak)],
  ["selection.col.drift", (l) => fmtStat(l.slope)],
  ["selection.col.start", (l) => fmtStat(l.value_start)],
  ["selection.col.end", (l) => fmtStat(l.value_end)],
  ["selection.col.delta", (l) => fmtStat(l.delta)],
  ["selection.col.n", (l) => numeroOuTraco(l.n, 0)],
];

function renderSelectionRange() {
  if (!selection) return;
  setPlain($("selection-range"),
    `${fmtNum(selection.start, 2)} – ${fmtNum(selection.end, 2)} s · Δt ${fmtNum(selection.end - selection.start, 2)} s`);
}

async function measureSelection() {
  if (!selection || !lastPlotOptions) return;
  const request = ++statsRequest;
  $("selection-panel").classList.remove("hidden");
  renderSelectionRange();
  setText($("selection-note"), "selection.measuring");
  try {
    const resp = await fetch("/api/series/stats", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ options: lastPlotOptions, start: selection.start, end: selection.end,
                             relative: plotRelative() }),
    });
    const data = await resp.json();
    if (request !== statsRequest) return;
    if (!resp.ok) throw new Error(data.error || t("selection.error"));
    lastStats = data;
    const unidade = data.channels[0]?.unit || "";
    setText($("selection-note"), plotRelative() ? "selection.noteRelative" : "selection.note", { unit: unidade });
    renderSelectionTable(data);
  } catch (err) {
    if (request !== statsRequest) return;
    lastStats = null;
    setText($("selection-note"), "common.failed", { msg: err.message });
    $("selection-table").innerHTML = "";
  }
}

function renderSelectionTable(data) {
  const tabelaEl = $("selection-table");
  tabelaEl.innerHTML = "";
  const cabeca = tabelaEl.createTHead().insertRow();
  STAT_COLUNAS.forEach(([chave]) => {
    const th = document.createElement("th");
    th.textContent = t(chave);
    cabeca.appendChild(th);
  });
  const corpo = tabelaEl.createTBody();
  data.channels.forEach((linha) => {
    const tr = corpo.insertRow();
    STAT_COLUNAS.forEach(([, valor]) => { tr.insertCell().textContent = valor(linha); });
  });
}

function selectionText() {
  if (!lastStats) return "";
  const linhas = [STAT_COLUNAS.map(([chave]) => t(chave)).join("\t"),
                  ...lastStats.channels.map((l) => STAT_COLUNAS.map(([, v]) => v(l).replace("—", "")).join("\t"))];
  return `${t("selection.copyHeader", { start: lastStats.start, end: lastStats.end })}\n` + linhas.join("\n");
}

const TOOL_HINTS = {
  zoom: "plot.hintZoom",
  select: "plot.hintSelect",
  mark: "plot.hintMark",
};

function setPlotTool(tool) {
  document.querySelector(`input[name="plot-tool"][value="${tool}"]`).checked = true;
  setText($("plot-hint"), TOOL_HINTS[tool]);
  if ($("plot").data) {
    Plotly.relayout($("plot"), { dragmode: { select: "select", mark: false }[tool] ?? "zoom" });
  }
  if (tool !== "mark") $("plot").classList.remove("near-marker");
}

document.querySelectorAll('input[name="plot-layout"]').forEach((el) => el.addEventListener("change", () => {
  rememberPlotView();
  if (lastPlotData) renderPlot(lastPlotData);
}));
$("plot-relative").addEventListener("change", () => {
  rememberPlotView();
  if (lastPlotData) renderPlot(lastPlotData);
  if (selection) measureSelection();       // os níveis mudam com a origem
  scheduleAnalysis();
});
document.querySelectorAll('input[name="plot-tool"]').forEach((el) =>
  el.addEventListener("change", () => setPlotTool(el.value)));
$("btn-selection-clear").addEventListener("click", () => clearSelection());
// O trecho medido vira uma linha da calibração: os números são os do
// servidor (/api/series/stats), guardados como estavam ao enviar
$("btn-selection-calib").addEventListener("click", () => {
  if (!lastStats || !lastPlotOptions) return;
  const arquivo = (lastPlotOptions.files || [lastPlotOptions.file]).filter(Boolean).map(baseName).join(" + ");
  const n = addCalibrationRow({
    source: "series", file: arquivo, start: lastStats.start, end: lastStats.end, axis: "s",
    unit: lastStats.channels[0]?.unit || "", relative: plotRelative(),
    label: `${arquivo} · ${fmtNum(lastStats.start, 2)}–${fmtNum(lastStats.end, 2)} s`,
    curves: lastStats.channels.map((c) => ({ key: c.channel, name: c.channel, mean: c.mean, std: c.std, n: c.n })),
  });
  setText($("selection-note"), "calib.sent", { n });
});
$("btn-selection-copy").addEventListener("click", async () => {
  const texto = selectionText();
  if (!texto) return;
  try {
    await navigator.clipboard.writeText(texto);
    setText($("selection-note"), "selection.copied");
  } catch {
    showError(t("selection.copyBlocked"));
  }
});

// Atalhos do gráfico (fora de campos de texto, só na aba Séries)
document.addEventListener("keydown", (e) => {
  // Campos onde se digita ficam com as teclas; caixas de marcar e botões não
  const digitando = e.target.closest(
    "textarea, select, [contenteditable], input:not([type=checkbox]):not([type=radio]):not([type=button])");
  if (e.ctrlKey || e.metaKey || e.altKey || digitando) return;
  if ($("tab-series-main").classList.contains("hidden") || !lastPlotData) return;
  const k = e.key.toLowerCase();
  if (k === "1" || k === "2") {
    document.querySelector(`input[name="plot-layout"][value="${k === "1" ? "separate" : "overlay"}"]`).click();
  } else if (k === "d") {
    $("plot-relative").click();
  } else if (k === "b") {
    $("show-raw").click();
  } else if (k === "m" || k === "z" || k === "a") {
    setPlotTool({ m: "select", z: "zoom", a: "mark" }[k]);
  } else if (k === "escape" && selection) {
    clearSelection();
  } else {
    return;
  }
  e.preventDefault();
});

function updateChannelDropdown(channels) {
  if (JSON.stringify(channels) === JSON.stringify(shared.lastChannels)) return;
  shared.lastChannels = channels;
  const sel = $("tempcomp-channel");
  const current = sel.value;
  sel.innerHTML = "";
  channels.forEach((ch) => {
    const opt = document.createElement("option");
    opt.value = ch; opt.textContent = ch;
    sel.appendChild(opt);
  });
  sel.value = channels.includes(current) ? current
            : (channels.includes("FBG") ? "FBG" : channels[0]);
}

// ── Ações ────────────────────────────────────────────────────────────────────
// O último processamento mostrado: a leitura e os detalhes são montados de
// novo dele quando o idioma muda
let lastProcess = null;   // {data, opts}

// Um processamento por vez, na ordem dos pedidos: o gráfico e o CSV gravado
// são sempre do último (trocar de arquivo no meio de um longo não volta atrás)
let processing = Promise.resolve();
let processSeq = 0;
let joinedOnScreen = false;   // o último pedido foi da junção (para abrir/fechar o cartão saber se refaz)

// `files`: força estes arquivos (um só, no processamento em lote)
export async function processData({ save = true, files = null } = {}) {
  const opts = { ...collectOptions(), save };
  if (files) opts.files = files;
  if (!opts.file) { showError(t("series.pickFileFirst")); return; }
  const invalido = checkFields($("tab-series-sidebar"));
  if (invalido) {        // nem vai ao servidor: o campo diz o que corrigir
    showFixField($("status-text"), invalido);
    markStale("plot", "stale.fixFieldSidebar");
    return;
  }
  const pedido = ++processSeq;
  joinedOnScreen = (opts.files?.length || 0) > 1;
  const vez = processing.then(() => runProcess(opts, pedido));
  processing = vez.catch(() => {});
  return vez;
}

async function runProcess(opts, pedido) {
  if (!opts.save && pedido !== processSeq) return;   // prévia já superada por um pedido mais novo
  setBusy(true);
  showError("");
  $("status-text").classList.remove("status-error");
  setText($("status-text"), "series.processing");
  try {
    const resp = await fetch("/api/process", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(opts),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || t("series.processError"));

    updateChannelDropdown(data.channels);
    markStale("plot");
    lastPlotOptions = opts;
    renderPlot(data);
    if (selection) measureSelection();       // o processamento mudou: a medição também
    scheduleAnalysis();                      // e as estatísticas por intervalo
    if (data.processed_file) shared.vizPendingFile = data.processed_file;
    if (data.existing_file) {
      (opts.files || [opts.file]).forEach((path) => {
        seriesStateFor(path).processed = data.existing_file;
      });
      renderSeriesFiles();
    }
    lastProcess = { data, opts };
    const csv = data.processed_file || data.existing_file;
    const tempos = data.time.filter((v) => v !== null);
    const duracao = tempos.length > 1 ? tempos[tempos.length - 1] - tempos[0] : 0;
    setReadout($("status-text"), () => ({
      partes: [
        [fmtNum(data.n_samples, 0), t("series.samples", { n: data.n_samples })],
        [fmtNum(duracao, 0), "s"],
        (opts.files?.length || 0) > 1 ? [opts.files.length, t("series.filesJoined")] : null,
        [data.channels.join(", "), ""],
      ],
      estado: data.processed_file ? { texto: t("series.csvSaved"), tipo: "ok", title: shortName(data.processed_file) }
        : csv ? { texto: t("series.previewOldCsv"), tipo: "info", title: t("series.previewOldCsvTitle") }
        : { texto: t("series.previewNoCsv"), tipo: "warn", title: t("series.previewNoCsvTitle") },
    }));
    renderStatusDetails();
    statusCsv = csv;
    $("btn-open-viz").classList.toggle("hidden", !csv);
  } catch (err) {
    lastProcess = null;
    showError(err.message);
    setText($("status-text"), "series.processFailed", { msg: err.message });
    $("status-text").classList.add("status-error");
    markStale("plot", "stale.processFailed");
    setStatusDetails([]);
    $("btn-open-viz").classList.add("hidden");
  } finally {
    setBusy(false);
  }
}

// ── Detalhes do processamento (relatório e avisos) ──────────────────────────
let statusCsv = null;

// O relatório e os avisos vêm do servidor, já no idioma do pedido
function renderStatusDetails() {
  if (!lastProcess) return;
  const { data } = lastProcess;
  const csv = data.processed_file || data.existing_file;
  const detalhes = [];
  if (csv) detalhes.push({ texto: `CSV: ${shortName(csv)}` });
  if (data.plot_stride > 1) detalhes.push({ texto: t("series.decimated", { stride: data.plot_stride }) });
  (data.report || []).forEach((texto) => detalhes.push({ texto }));
  (data.warnings || []).forEach((texto) => detalhes.push({ texto: `⚠ ${texto}`, aviso: true }));
  setStatusDetails(detalhes);
}

function setStatusDetails(linhas) {
  const lista = $("status-details");
  lista.innerHTML = "";
  linhas.forEach(({ texto, aviso }) => {
    const li = document.createElement("li");
    li.textContent = texto;
    if (aviso) li.className = "warn";
    lista.appendChild(li);
  });
  const avisos = linhas.filter((l) => l.aviso).length;
  const botao = $("btn-status-details");
  botao.classList.toggle("hidden", !linhas.length);
  botao.classList.toggle("warn", avisos > 0);
  if (avisos) setText(botao, "series.warningCount", { n: avisos });
  else setText(botao, "series.details");
  showStatusDetails(avisos > 0);        // avisos aparecem sem precisar pedir
}

// Idioma trocado: o relatório e os avisos do servidor são pedidos de novo
// (só a prévia, sem gravar o CSV); o resto da leitura não muda
async function refreshProcessMessages() {
  const pedido = lastProcess;
  if (!pedido || !((pedido.data.report || []).length || (pedido.data.warnings || []).length)) return;
  try {
    const resp = await fetch("/api/process", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...pedido.opts, save: false }),
    });
    const data = await resp.json();
    if (!resp.ok || lastProcess !== pedido) return;      // falhou, ou já houve outro processamento
    pedido.data.report = data.report;
    pedido.data.warnings = data.warnings;
    renderStatusDetails();
  } catch { /* fica o texto anterior */ }
}

function showStatusDetails(mostrar) {
  $("status-details").classList.toggle("hidden", !mostrar || !$("status-details").children.length);
  $("btn-status-details").setAttribute("aria-expanded", String(mostrar));
}

$("btn-status-details").addEventListener("click", () =>
  showStatusDetails($("status-details").classList.contains("hidden")));
$("btn-open-viz").addEventListener("click", () => {
  if (!statusCsv) return;
  shared.vizPendingFile = statusCsv;           // já chega marcado na aba Visualização
  switchTab("viz");
});

async function downloadCsv() {
  const opts = collectOptions();
  if (!opts.file) { showError(t("series.pickFileFirst")); return; }
  showError("");
  try {
    const resp = await fetch("/api/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(opts),
    });
    if (!resp.ok) {
      const data = await resp.json();
      throw new Error(data.error || t("series.csvError"));
    }
    saveBlob(await resp.blob(), opts.file.split("/").pop().replace(/\.[^.]+$/, "") + "_processado.csv");
  } catch (err) {
    showError(err.message);
  }
}

export function makeInput(type, className, value, placeholder) {
  const inp = document.createElement("input");
  inp.type = type; inp.className = className;
  if (type === "number") inp.step = "any";
  inp.value = value ?? ""; inp.placeholder = placeholder;
  return inp;
}

// Prioridade dos valores: edição atual na tela > setup carregado > padrão.
function sensorRow(ch, data, previous) {
  const fromSetup = shared.currentSetup?.sensors?.find((s) => s.channel === ch);
  const band = fromSetup?.band;
  const nominal = data.nominal[ch];

  const row = document.createElement("div");
  row.className = "sensor-row";
  row.dataset.channel = ch;
  row.dataset.unit = data.units[ch] || "nm";
  if (nominal != null) row.dataset.nominal = nominal;

  const caption = document.createElement("span");
  caption.className = "sensor-caption";
  const texto = document.createElement("span");
  texto.className = "sensor-caption-text";
  const ocultar = document.createElement("button");
  ocultar.type = "button";
  ocultar.className = "btn-link sensor-hide";
  ocultar.addEventListener("click", () => {
    setSensorHidden(row, row.dataset.hidden !== "1");
    syncTempChannels();
    markProjectDirty();
    scheduleAutoProcess();
  });
  caption.append(texto, ocultar);

  row.append(
    caption,
    makeInput("text", "sensor-name",
      previous?.name ?? fromSetup?.name ?? data.defaults?.[ch] ?? ch, ch),
    makeInput("number", "sensor-band-min",
      previous?.min ?? (band ? band[0] : ""), ""),
    makeInput("number", "sensor-band-max",
      previous?.max ?? (band ? band[1] : ""), ""),
    makeInput("number", "sensor-kt",
      previous?.kt ?? fromSetup?.temp_sensitivity ?? "", "K_T"),
  );
  const kt = row.querySelector(".sensor-kt");
  kt.min = "0";
  kt.step = "any";
  row.dataset.hidden = (previous?.hidden ?? fromSetup?.hidden) ? "1" : "0";
  labelSensorRow(row);
  return row;
}

// Textos de uma linha de sensor (de novo quando o idioma muda; os valores ficam)
function labelSensorRow(row) {
  const ch = row.dataset.channel;
  const nominal = row.dataset.nominal;
  row.querySelector(".sensor-caption-text").textContent = nominal !== undefined
    ? `${ch} · λ₀ ≈ ${fmtNum(Number(nominal))} ${row.dataset.unit}`
    : t("sensors.noReadings", { ch });
  row.querySelector(".sensor-band-min").placeholder = t("sensors.minPlaceholder");
  row.querySelector(".sensor-band-max").placeholder = t("sensors.maxPlaceholder");
  [["sensor-name", "sensors.nameOf"], ["sensor-band-min", "sensors.bandMinOf"], ["sensor-band-max", "sensors.bandMaxOf"],
   ["sensor-kt", "sensors.ktOf"]].forEach(([classe, chave]) =>
    row.querySelector(`.${classe}`).setAttribute("aria-label", t(chave, { ch })));
  row.querySelector(".sensor-kt").title = t("sensors.ktTitle");
  labelHideButton(row);
}

// Resumo do arquivo aberto (amostras, fs, duração, início), no idioma atual
let fileInfo = null;

// Segundos de cada unidade de tempo e o nome dela ("Tempo no arquivo")
const SEGUNDOS = { ms: 1e-3, s: 1, min: 60, h: 3600 };
const NOME_DA_UNIDADE = { ms: "time.ms", s: "time.s", min: "time.min", h: "time.h" };

// Quanto o tempo lido muda com a unidade escolhida em vez da detectada
function timeFactor() {
  const detectada = fileInfo?.time_unit_detected;
  const escolhida = $("time-unit").value;
  if (!detectada || !(escolhida in SEGUNDOS)) return 1;
  return SEGUNDOS[escolhida] / SEGUNDOS[detectada];
}

function renderTimeUnit() {
  const detectada = fileInfo?.time_unit_detected;
  $("time-unit-field").classList.toggle("hidden", !fileInfo);
  // Datas e horas no arquivo: o tempo já é absoluto, a unidade não se aplica
  $("time-unit").disabled = Boolean(fileInfo) && !detectada;
  $("time-unit").querySelector('option[value="auto"]').textContent =
    !fileInfo ? t("time.auto")
      : detectada ? t("time.autoDetected", { unit: t(NOME_DA_UNIDADE[detectada]) })
        : t("time.autoDates");
}

export function renderFileInfo() {
  renderTimeUnit();
  if (!fileInfo) { setPlain($("file-info"), ""); return; }
  const fator = timeFactor();
  const info = [`${fmtNum(fileInfo.n_samples, 0)} ${t("series.samples", { n: fileInfo.n_samples })}`];
  if (fileInfo.fs) info.push(`≈ ${fmtNum(fileInfo.fs / fator, 4)} Hz`);
  info.push(`${fmtNum(fileInfo.duration_s * fator, 1)} s`);
  if (fileInfo.time_origin) info.push(t("sensors.fileStart", { time: fileInfo.time_origin.replace("T", " ") }));
  setPlain($("file-info"), info.join(" · "));
}

export async function loadChannels() {
  const file = $("file-select").value;
  const list = $("sensor-list");
  if (!file) { list.innerHTML = hintHtml("sensors.pickFile"); return; }
  try {
    const resp = await fetch("/api/channels?file=" + encodeURIComponent(file));
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || t("sensors.channelsError"));

    // Preserva o que já foi editado para canais de mesmo nome
    const previous = {};
    document.querySelectorAll(".sensor-row").forEach((row) => {
      previous[row.dataset.channel] = {
        name: row.querySelector(".sensor-name").value,
        min: row.querySelector(".sensor-band-min").value,
        max: row.querySelector(".sensor-band-max").value,
        kt: row.querySelector(".sensor-kt").value,
        hidden: row.dataset.hidden === "1",
      };
    });

    list.innerHTML = "";
    const cabecalho = document.createElement("div");
    cabecalho.className = "sensor-head";
    ["sensors.headName", "sensors.headBandMin", "sensors.headBandMax", null].forEach((chave) => {
      const span = document.createElement("span");
      if (chave) setText(span, chave);
      else span.textContent = "K_T pm/°C";
      cabecalho.appendChild(span);
    });
    cabecalho.lastChild.dataset.i18nTitle = "sensors.headKtTitle";
    cabecalho.lastChild.title = t("sensors.headKtTitle");
    list.appendChild(cabecalho);
    const grupo = document.createElement("details");
    grupo.className = "hidden-sensors hidden";
    grupo.id = "hidden-sensors";
    grupo.innerHTML = '<summary></summary><div id="hidden-sensor-list"></div>';
    list.appendChild(grupo);
    data.channels.forEach((ch) => {
      const row = sensorRow(ch, data, previous[ch]);
      list.insertBefore(row, grupo);
      setSensorHidden(row, row.dataset.hidden === "1");
    });

    fileInfo = data;
    renderFileInfo();
    syncTempChannels();
  } catch (err) {
    list.innerHTML = "";
    fileInfo = null;
    renderFileInfo();
    showError(err.message);
  }
}

export function syncTempChannels() {
  const names = visibleSensorRows()                 // coluna oculta não serve de referência
    .map((row) => row.querySelector(".sensor-name").value.trim() || row.dataset.channel);
  if (names.length) updateChannelDropdown(names);
}

export async function loadSetupList(selectValue) {
  const resp = await fetch("/api/setups");
  const data = await resp.json();
  const sel = $("setup-select");
  const current = selectValue ?? sel.value;
  sel.innerHTML = `<option value="" data-i18n="common.none">${t("common.none")}</option>`;
  data.setups.forEach((name) => {
    const opt = document.createElement("option");
    opt.value = name; opt.textContent = name;
    sel.appendChild(opt);
  });
  sel.value = data.setups.includes(current) ? current : "";
}

// Aplica um setup salvo às linhas de sensor (sobrescreve nome e banda)
export async function applySetup(name) {
  if (!name) { shared.currentSetup = null; return; }
  const resp = await fetch("/api/setups/" + encodeURIComponent(name));
  const data = await resp.json();
  if (!resp.ok) throw new Error(data.error || t("sensors.setupLoadError"));
  shared.currentSetup = data;
  $("setup-name").value = data.name || name;
  document.querySelectorAll(".sensor-row").forEach((row) => {
    const sensor = data.sensors.find((s) => s.channel === row.dataset.channel);
    if (!sensor) return;
    row.querySelector(".sensor-name").value = sensor.name || row.dataset.channel;
    row.querySelector(".sensor-band-min").value = sensor.band ? sensor.band[0] : "";
    row.querySelector(".sensor-band-max").value = sensor.band ? sensor.band[1] : "";
    row.querySelector(".sensor-kt").value = sensor.temp_sensitivity ?? "";
    setSensorHidden(row, Boolean(sensor.hidden));
  });
  syncTempChannels();
}

async function saveSetup() {
  const name = $("setup-name").value.trim();
  if (!name) { showError(t("sensors.setupNameRequired")); return; }
  showError("");
  try {
    const resp = await fetch("/api/setups", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ setup_name: name, sensors: collectSensors() }),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || t("sensors.setupSaveError"));
    await loadSetupList(data.name);
    await applySetup(data.name);
    setText($("status-text"), "sensors.setupSaved", { name: data.name });
  } catch (err) {
    showError(err.message);
  }
}

// Banda = λ₀ ± maxHalfWidth, limitada à metade da distância até a grade
// vizinha para que bandas de grades próximas nunca se sobreponham.
function suggestBands(maxHalfWidth = 2.0) {
  const rows = visibleSensorRows();
  const nominals = rows.filter((r) => r.dataset.nominal).map((r) => Number(r.dataset.nominal));
  rows.forEach((row) => {
    const min = row.querySelector(".sensor-band-min");
    const max = row.querySelector(".sensor-band-max");
    if (!row.dataset.nominal || min.value || max.value) return;
    const nominal = Number(row.dataset.nominal);
    const gaps = nominals.map((n) => Math.abs(n - nominal)).filter((d) => d > 0);
    const halfWidth = Math.min(maxHalfWidth, ...gaps.map((d) => d / 2));
    min.value = (nominal - halfWidth).toFixed(3);
    max.value = (nominal + halfWidth).toFixed(3);
  });
  scheduleAutoProcess();
}

export async function loadFileList(selectValue) {
  const resp = await fetch("/api/files");
  const data = await resp.json();
  shared.rawFiles = data.files;

  // Só o catálogo do que existe em data/; o projeto escolhe o que usar
  const sel = $("file-select");
  const atual = sel.value;
  sel.innerHTML = "";
  projectSeriesPaths().forEach((path) => sel.add(new Option(shortName(path), path)));
  if (selectValue && projectSeriesPaths().includes(selectValue)) sel.value = selectValue;
  else if (projectSeriesPaths().includes(atual)) sel.value = atual;

  $("raw-kind-hint").textContent = "";
  renderSeriesFiles();
  renderSpectraFiles();
}

// Extensões que o servidor aceita (RAW_EXTENSIONS em webapp/app.py): de uma
// pasta enviada inteira, o resto (fotos, anotações) fica de fora sem erro
const DATA_EXTENSIONS = [".asc", ".txt", ".csv", ".dat", ".tsv", ".prn", ".spec", ".bin"];
const UPLOAD_BATCH = 25;     // arquivos por requisição

// `fileList`: os arquivos de um <input> (os de uma pasta trazem o caminho em
// webkitRelativePath) ou [{file, path}] de uma pasta solta na área
export async function uploadFiles(fileList) {
  const todos = [...(fileList || [])].map((f) => (f instanceof File ? { file: f, path: f.webkitRelativePath || f.name } : f));
  const daPasta = (a) => a.path.includes("/");
  const extensao = (nome) => nome.slice(nome.lastIndexOf(".")).toLowerCase();
  const arquivos = todos.filter((a) => !daPasta(a)
    || (!a.file.name.startsWith(".") && DATA_EXTENSIONS.includes(extensao(a.file.name))));
  const ignorados = todos.length - arquivos.length;
  if (!arquivos.length) {
    if (todos.length) showError(t("upload.noDataFiles", { extensions: DATA_EXTENSIONS.join(", ") }));
    return;
  }
  showError("");
  try {
    await sendFiles(arquivos, ignorados);
  } finally {
    hideProgress();
  }
}

// Envia em lotes e põe no projeto, com o aviso de progresso à vista: com
// centenas de arquivos, a tela ficava parada até a lista aparecer de uma vez
async function sendFiles(arquivos, ignorados) {
  const enviados = [];
  const erros = [];
  for (let i = 0; i < arquivos.length; i += UPLOAD_BATCH) {
    const lote = arquivos.slice(i, i + UPLOAD_BATCH);
    const progresso = arquivos.length > 1
      ? ["upload.sendingMany", { done: Math.min(i + lote.length, arquivos.length), total: arquivos.length }]
      : ["upload.sendingOne", { name: lote[0].file.name }];
    [$("status-text"), $("spectra-status")].forEach((el) => setText(el, ...progresso));
    showProgress(...progresso, i / arquivos.length);
    const form = new FormData();
    lote.forEach(({ file, path }) => form.append("file", file, path));
    try {
      const resp = await fetch("/api/upload", { method: "POST", body: form });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || t("upload.error"));
      enviados.push(...(data.files || [data.file]));
      erros.push(...(data.errors || []));
    } catch (err) {
      erros.push(err.message);
    }
  }

  showProgress("upload.reading", { n: enviados.length });
  await loadFileList();
  await addFilesAndShow(enviados);
  if (ignorados) appendReadoutNote($("spectra-status"), "upload.skipped", { n: ignorados });
  if (erros.length) showError(erros.slice(0, 5).join(" · ") + (erros.length > 5 ? t("upload.andMore", { n: erros.length - 5 }) : ""));
}

// Põe os arquivos no projeto e já mostra um de cada tipo; os espectros
// entram de uma vez (centenas de arquivos não abrem um por um)
export async function addFilesAndShow(paths) {
  if (!paths.length) return;
  const espectrosNovos = paths.filter((path) => fileKind(path) === "spectrum");
  if (espectrosNovos.length) await addSpectraToProject(espectrosNovos);
  for (const path of paths.filter((p) => fileKind(p) !== "spectrum")) await addFileToProject(path);
  markProjectDirty();

  const series = paths.filter((path) => fileKind(path) !== "spectrum");
  const espectros = paths.length - series.length;
  const naAbaSeries = !$("tab-series-sidebar").classList.contains("hidden");
  if (espectros && !series.length && naAbaSeries) switchTab("spectra");
  if (series.length) {
    await processData({ save: false });
    if (espectros) appendReadoutNote($("status-text"), "upload.spectraMoved", { n: espectros });
  }
}

// ── Savitzky-Golay pelos dados ───────────────────────────────────────────────
// O servidor testa janelas e ordens por validação cruzada no sinal como chega
// ao filtro e devolve a melhor; aqui ela vai para os campos, que reprocessam
async function chooseSavgolFromData() {
  const opts = collectOptions();
  if (!opts.file) { showError(t("series.pickFileFirst")); return; }
  const botao = $("btn-savgol-auto");
  const nota = $("savgol-auto-note");
  botao.disabled = true;
  nota.classList.remove("hidden");
  setText(nota, "savgol.autoBusy");
  try {
    const resp = await fetch("/api/savgol/auto", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(opts),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || t("savgol.autoError"));
    $("savgol-window").value = data.window;
    $("savgol-poly").value = data.order;
    $("savgol-enabled").checked = true;
    setText(nota, "savgol.autoResult", { window: data.window, order: data.order, cutoff: fmtNum(data.cutoff_hz, 3) });
    if (data.warnings.length) nota.append(` ${data.warnings.join(" ")}`);
    ["input", "change"].forEach((tipo) => $("savgol-window").dispatchEvent(new Event(tipo, { bubbles: true })));
  } catch (err) {
    setPlain(nota, err.message);
  } finally {
    botao.disabled = false;
  }
}

// ── Wiring ───────────────────────────────────────────────────────────────────
$("btn-process").addEventListener("click", () => processData());
$("btn-savgol-auto").addEventListener("click", () => chooseSavgolFromData().catch((err) => showError(err.message)));
$("btn-download").addEventListener("click", downloadCsv);
$("btn-setup-save").addEventListener("click", saveSetup);
$("btn-suggest-bands").addEventListener("click", () => { suggestBands(); markProjectDirty(); });
$("file-upload").addEventListener("change", (e) =>
  uploadFiles(e.target.files).catch((err) => showError(err.message)).finally(() => { e.target.value = ""; }));

// Delegação: cobre também os inputs criados dinamicamente (sensores/marcações)
let debounceTimer = null;
export function scheduleAutoProcess() {
  if (!$("auto-process").checked) return;
  clearTimeout(debounceTimer);
  debounceTimer = setTimeout(processData, 400);
}

// ── Aba Séries temporais ─────────────────────────────────────────────────────
export function saveCurrentSeriesState() {
  const path = $("file-select").value;
  if (!path || !document.querySelectorAll(".sensor-row").length) return;
  const sensors = collectSensors();
  const processing = collectProcessing();
  // Juntos, os arquivos são um sinal só: todos os marcados ficam com o que está na tela
  const arquivos = joining() && concatFiles().includes(path) ? concatFiles() : [path];
  arquivos.forEach((arquivo) => {
    const state = seriesStateFor(arquivo);
    state.sensors = structuredClone(sensors);
    state.processing = structuredClone(processing);
  });
}

export function applySensors(sensors) {
  (sensors || []).forEach((sensor) => {
    const row = document.querySelector(`.sensor-row[data-channel="${CSS.escape(sensor.channel)}"]`);
    if (!row) return;
    row.querySelector(".sensor-name").value = sensor.name || "";
    const [low, high] = sensor.band || [sensor.band_min ?? "", sensor.band_max ?? ""];
    row.querySelector(".sensor-band-min").value = low ?? "";
    row.querySelector(".sensor-band-max").value = high ?? "";
    row.querySelector(".sensor-kt").value = sensor.temp_sensitivity ?? "";
    setSensorHidden(row, Boolean(sensor.hidden));
  });
  syncTempChannels();
}

// O seletor escondido guarda o arquivo em edição; as opções vêm do projeto
function syncSeriesOptions() {
  const select = $("file-select");
  const current = select.value;
  select.innerHTML = "";
  projectSeriesPaths().forEach((path) => select.add(new Option(shortName(path), path)));
  if (projectSeriesPaths().includes(current)) select.value = current;
}

export function renderSeriesFiles() {
  syncSeriesOptions();
  const box = $("series-files");
  const current = $("file-select").value;
  box.innerHTML = "";
  projectSeriesPaths().forEach((path) => {
    const state = seriesStateFor(path);
    const include = document.createElement("input");
    include.type = "checkbox";
    include.className = "series-include";
    include.checked = state.include;
    include.title = t("series.includeTitle");
    include.addEventListener("change", () => {
      state.include = include.checked;
      scheduleConcatPlan();
      markProjectDirty();
      if ($("card-concat").open) processData({ save: false });   // a junção mudou
    });
    box.appendChild(fileRow(path, {
      selected: path === current, onSelect: showSeriesFile, checkbox: include,
      note: state.processed ? t("series.processedNote") : "",
    }));
  });
  if (!box.children.length) box.innerHTML = hintHtml("series.noFiles");
  document.body.classList.toggle("no-series", !projectSeriesPaths().length);
  $("card-concat").classList.toggle("hidden", projectSeriesPaths().length < 2);
  renderEmptyFiles("series");
  renderFilePicker("series");
  scheduleConcatPlan();
}

async function showSeriesFile(path) {
  await selectSeriesFile(path);
  await processData({ save: false });
}

export async function selectSeriesFile(path) {
  if (path !== $("file-select").value) {
    saveCurrentSeriesState();
    clearSelection({ redraw: false });
    resetAnalysis();
  }
  const novo = !(path in seriesState);
  seriesStateFor(path);          // entra no projeto, se ainda não estava
  syncSeriesOptions();
  $("file-select").value = path;
  renderSeriesFiles();
  await loadChannels();

  const state = seriesStateFor(path);
  if (state.processing) applyProcessing(state.processing);
  if (state.sensors) applySensors(state.sensors);
  if (novo) markProjectDirty();   // só olhar um arquivo não muda o projeto
}

function copySeriesOptions() {
  saveCurrentSeriesState();
  const current = $("file-select").value;
  const source = seriesState[current];
  if (!source) return;
  projectSeriesPaths().filter((path) => path !== current).forEach((path) => {
    const state = seriesStateFor(path);
    state.processing = structuredClone(source.processing);
    state.sensors = structuredClone(source.sensors);
  });
  markProjectDirty();
  setText($("status-text"), "series.optionsCopied");
}

async function processAll() {
  const files = concatFiles();
  if (!files.length) { showError(t("series.checkOneFile")); return; }
  showError("");

  for (const [i, path] of files.entries()) {
    setText($("status-text"), "series.processingBatch", { i: i + 1, total: files.length, name: shortName(path) });
    await selectSeriesFile(path);
    await processData({ files: [path] });
  }
  setText($("status-text"), "series.batchDone", { n: files.length });
}


// ── Concatenação: quem entra, em que ordem e onde emenda ────────────────────
let concatPlan = null;
let concatTimer = null;

const concatFiles = () => projectSeriesPaths().filter((path) => seriesStateFor(path).include);
// Cartão aberto, dois ou mais marcados e um deles na tela: os arquivos são
// processados como um sinal só (um arquivo desmarcado aparece sozinho)
const joining = () => $("card-concat").open && concatFiles().length >= 2
  && concatFiles().includes($("file-select").value);

function moveSeriesFile(path, direcao) {
  const i = seriesOrder.indexOf(path);
  const j = i + direcao;
  if (i < 0 || j < 0 || j >= seriesOrder.length) return;
  [seriesOrder[i], seriesOrder[j]] = [seriesOrder[j], seriesOrder[i]];
  renderSeriesFiles();                 // a lista de arquivos segue a mesma ordem
  markProjectDirty();
  if (joining()) processData({ save: false });   // outra ordem, outro sinal
}

function concatRow(path, posicao, total, parte) {
  const row = document.createElement("div");
  row.className = "concat-row";

  const numero = document.createElement("span");
  numero.className = "concat-index";
  numero.textContent = `${posicao + 1}.`;

  const nome = document.createElement("span");
  nome.className = "concat-name";
  nome.textContent = baseName(path);
  nome.title = path;

  const botao = (texto, titulo, direcao, desabilitado) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "concat-move";
    b.textContent = texto;
    b.title = titulo;
    b.disabled = desabilitado;
    b.addEventListener("click", () => moveSeriesFile(path, direcao));
    return b;
  };

  const faixa = document.createElement("span");
  faixa.className = "concat-range";
  if (parte) {
    const pausa = parte.source === "relógio" ? t("concat.clockPause", { gap: fmtNum(parte.gap, 3) }) : "";
    faixa.textContent = `${fmtNum(parte.start, 4)} s → ${fmtNum(parte.end, 4)} s · ` +
      `${fmtNum(parte.n_samples, 0)} ${t("series.samples", { n: parte.n_samples })}${pausa}`;
  } else {
    faixa.textContent = "—";
  }

  row.append(numero, nome,
             botao("↑", t("concat.moveUp"), -1, posicao === 0),
             botao("↓", t("concat.moveDown"), +1, posicao === total - 1),
             faixa);
  return row;
}

function renderConcatRows(arquivos, plano) {
  const lista = $("concat-list");
  lista.innerHTML = "";
  arquivos.forEach((path, i) => lista.appendChild(
    concatRow(path, i, arquivos.length, plano?.parts?.[i])));
  if (!arquivos.length) lista.innerHTML = hintHtml("concat.noneChecked");
}

async function refreshConcatPlan() {
  const arquivos = concatFiles();
  renderConcatRows(arquivos, null);         // a ordem aparece sem esperar o servidor
  $("btn-process-join").disabled = arquivos.length < 2;

  if (arquivos.length < 2) {
    concatPlan = null;
    setText($("concat-summary"), "concat.checkTwo");
    return;
  }
  setText($("concat-summary"), "concat.reading");
  try {
    const resp = await fetch("/api/concat/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ files: arquivos, time_unit: $("time-unit").value }),
    });
    const dados = await resp.json();
    if (!resp.ok) throw new Error(dados.error || t("concat.previewError"));
    if (arquivos.join("|") !== concatFiles().join("|")) return;   // já mudou de novo
    concatPlan = dados;
    renderConcatRows(arquivos, dados);
    setText($("concat-summary"), "concat.summary",
            { files: dados.parts.length, samples: dados.n_samples, total: dados.total_duration });
    if (dados.warnings.length) showError(dados.warnings.join(" "));
  } catch (err) {
    concatPlan = null;
    setText($("concat-summary"), "concat.noPreview", { msg: err.message });
  }
}

function scheduleConcatPlan() {
  if (!$("card-concat").open) { concatPlan = null; return; }
  clearTimeout(concatTimer);
  concatTimer = setTimeout(() => refreshConcatPlan(), 200);
}

async function processJoined() {
  const arquivos = concatFiles();
  if (arquivos.length < 2) { showError(t("concat.checkTwo")); return; }
  showError("");
  setText($("status-text"), "concat.joining", { n: arquivos.length });
  await processData({ files: arquivos });
}

// Abrir o cartão junta os marcados; fechar volta ao arquivo da lista. Só
// refaz quando o que está na tela é o outro caso (abrir um projeto já pede
// o certo)
$("card-concat").addEventListener("toggle", () => {
  if ($("card-concat").open) refreshConcatPlan();
  markProjectDirty();
  if (lastProcess && joining() !== joinedOnScreen) processData({ save: false });
});
$("btn-process-join").addEventListener("click",
  () => processJoined().catch((err) => showError(err.message)));
$("btn-copy-series").addEventListener("click", copySeriesOptions);
const SHOW_RAW_KEY = "braggflow.showRaw";
try { $("show-raw").checked = localStorage.getItem(SHOW_RAW_KEY) !== "0"; } catch { /* sem armazenamento */ }
$("show-raw").addEventListener("change", () => {
  try { localStorage.setItem(SHOW_RAW_KEY, $("show-raw").checked ? "1" : "0"); } catch { /* sem armazenamento */ }
  processData({ save: false });
});
$("btn-process-all").addEventListener("click", () => processAll().catch((err) => showError(err.message)));

// Outra unidade de tempo: o resumo do arquivo e a prévia da junção mudam junto
// (o reprocessamento vem do tratamento geral da barra lateral)
$("time-unit").addEventListener("change", () => {
  renderFileInfo();
  scheduleConcatPlan();
});

// ── Idioma trocado: o que esta aba desenha fora do HTML ─────────────────────
onLanguageChange(() => {
  renderSeriesFiles();                    // notas da lista e a concatenação
  document.querySelectorAll(".sensor-row").forEach(labelSensorRow);
  updateHiddenSummary();
  renderFileInfo();
  if (lastPlotData) renderPlot(lastPlotData);
  if (lastStats) {
    renderSelectionRange();
    renderSelectionTable(lastStats);
  }
  renderStatusDetails();
  refreshProcessMessages();
});

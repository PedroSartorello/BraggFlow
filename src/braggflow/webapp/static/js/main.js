// Ponto de entrada: ligações que atravessam as abas (barra lateral,
// atalhos de teclado) e a inicialização da página. Os demais módulos chegam
// pelas importações (tabs.js via series.js, analysis.js via spectra.js).

import { fitNow } from "./calibration.js";
import { $, checkServerBuild, showError, syncCardStyles, toggleStep } from "./core.js";
import { applySetup, loadChannels, loadFileList, loadSetupList, processData, scheduleAutoProcess, syncTempChannels } from "./series.js";
import { previewSpectrum } from "./spectra.js";
import { drawPlotMarkers, generateFigure, loadFigureOptions, onVizChange, scheduleFigure, sortMarkerRows } from "./viz.js";
import { markProjectDirty, openProjectGate, redo, saveProject, startupFinished, undo } from "./projects.js";

// Marcações (abaixo do gráfico das Séries ou no cartão da Figura): não mudam
// o processamento, só a figura e as estatísticas
document.addEventListener("change", (e) => {
  if (!e.target.closest("#marker-list")) return;
  markProjectDirty();
  sortMarkerRows();
  drawPlotMarkers();
  scheduleFigure();
});

$("sidebar").addEventListener("change", async (e) => {
  const el = e.target;
  if (el.closest("#marker-list")) return;     // na aba Figura: o tratamento das marcações (acima) cuida
  if (el.matches(".pick-series, .pick-spectrum, .list-filter, #auto-process, #file-upload, #spectra-upload, #spectra-upload-dir")) return;
  markProjectDirty();
  if (el.closest("#tab-spectra-sidebar")) return;   // espectros: spectra.js cuida (não reprocessa as séries)
  if (el.closest("#tab-calib-sidebar")) return;     // calibração: calibration.js cuida
  if (el.closest("#tab-viz-sidebar")) {
    await onVizChange(el);  // aba de visualização: atualiza a figura, não o processamento
    return;
  }
  if (el.id === "file-upload" || el.id === "setup-name") return;
  if (el.id === "tempcomp-enabled" && el.checked) $("delta-enabled").checked = true;
  if (el.id === "delta-enabled" && !el.checked) $("tempcomp-enabled").checked = false;
  if (el.classList.contains("step-switch") && el.checked) toggleStep(el.closest(".step"), true);
  syncCardStyles();
  try {
    if (el.classList.contains("sensor-name")) syncTempChannels();
    if (el.id === "file-select") await loadChannels();
    if (el.id === "setup-select") await applySetup(el.value);
  } catch (err) {
    showError(err.message);
    return;
  }
  scheduleAutoProcess();
});

document.addEventListener("keydown", (e) => {
  // Desfazer do projeto, fora dos campos onde se digita (lá vale o do campo)
  const tecla = e.key.toLowerCase();
  if ((e.ctrlKey || e.metaKey) && (tecla === "z" || tecla === "y")) {
    const digitando = e.target.closest(
      "textarea, [contenteditable], input:not([type=checkbox]):not([type=radio]):not([type=button]):not([type=color])");
    if (digitando || !$("project-gate").classList.contains("hidden")) return;
    e.preventDefault();
    (tecla === "y" || e.shiftKey ? redo : undo)().catch((err) => showError(err.message));
    return;
  }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
    e.preventDefault();                 // salva o projeto, não a página
    saveProject();
    return;
  }
  if (!e.ctrlKey || e.key !== "Enter") return;
  if (!$("tab-series-sidebar").classList.contains("hidden")) processData();
  else if (!$("tab-spectra-sidebar").classList.contains("hidden")) previewSpectrum();
  else if (!$("tab-calib-sidebar").classList.contains("hidden")) fitNow();
  else generateFigure();
});


syncCardStyles();
loadSetupList().catch((err) => showError(err.message));

// A tela de projetos aparece logo. O que abrir um projeto precisa (opções da
// figura e a lista de arquivos, que classifica cada arquivo de data/ e pode
// levar segundos) carrega por trás; abrir ou criar um projeto espera por isso.
// Antes, a tela só aparecia no fim, e se o usuário abrisse um projeto pelo
// botão nesse meio-tempo, ela reaparecia por cima dele.
(async function start() {
  await checkServerBuild();
  startupFinished(Promise.all([
    loadFigureOptions().catch((err) => showError(err.message)),
    loadFileList().catch((err) => showError(err.message)),
  ]));
  await openProjectGate().catch((err) => showError(err.message));
})();

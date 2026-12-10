# Web app

A browser front-end for the whole pipeline: import interrogator files and
spectra, process them, mark events, compute interval statistics and export
publication figures. It runs locally; nothing leaves your computer.

## Start it

After the [quick start](../README.md#quick-start), from the `BraggFlow`
folder. On Windows:

```bat
.venv\Scripts\python -m braggflow.webapp.app
```

On Linux and macOS:

```bash
.venv/bin/python -m braggflow.webapp.app
```

It opens the browser on http://127.0.0.1:5000, or on the next free port when
5000 is taken (on macOS the AirPlay receiver uses it). Options:

- `--port 5001` serves on that port;
- `--data-dir /path/to/my/data` uses another data folder;
- `--no-browser` does not open the browser.

With the virtual environment activated, `braggflow-web` is the same command.

The data folder is `--data-dir`, else `$BRAGGFLOW_DATA_DIR`, else `./data` in
the directory you start it from; the subfolders are created on start (see
[`data/README.md`](../data/README.md)). The server listens on `127.0.0.1` only
and has no login, so it is meant for your own machine. The page loads Plotly
from a CDN, so the first load needs internet access.

Quick try with the example data: run `examples/make_synthetic_data.py` with
the same Python (the quick start does), start the app, create a project in
the start screen and add `examples/data/synthetic_interrogator.asc` with
"Escolher no computador" (or drop it on the page).

## Installation problems

The message you see, and what to do. Commands are written for Windows; on
Linux and macOS, `.venv/bin/python` takes the place of `.venv\Scripts\python`.

- **`The token '&&' is not a valid statement separator`** (Windows
  PowerShell 5.1): it does not chain commands with `&&`. Run one command per
  line.
- **`Python was not found; run without arguments to install from the
  Microsoft Store`**: `python` is only the Store shortcut. Install Python from
  [python.org](https://www.python.org/downloads/) and use `py`, as in the
  quick start.
- **`'py' is not recognized`** (Python installed from the Microsoft Store):
  use `python -m venv .venv` instead; the other lines stay the same.
- **`running scripts is disabled on this system`** / **`a execução de scripts
  foi desabilitada neste sistema`** when activating `.venv`: PowerShell blocks
  `Activate.ps1`. You do not need to activate: the commands call
  `.venv\Scripts\python` directly.
- **`An Application Control policy has blocked this file`** /
  **`Uma política de Controle de Aplicativo bloqueou este arquivo`** on
  `braggflow-web.exe` (Windows 11, Smart App Control): pip writes that file
  unsigned. Start with `.venv\Scripts\python -m braggflow.webapp.app`, which
  runs the signed `python.exe`.
- **`'braggflow-web' is not recognized`** / **`command not found`**: the
  command only exists inside the virtual environment. Use the `python -m`
  line above.
- **`requires a different Python: 3.9.6 not in '>=3.10'`** (often macOS,
  whose `python3` from the Xcode tools is 3.9): install a newer Python from
  [python.org](https://www.python.org/downloads/) or Homebrew, delete the
  `.venv` folder and create it again with that Python (`python3.13 -m venv
  .venv`).
- **`ensurepip is not available`** (Debian, Ubuntu): install the venv module
  with `sudo apt install python3-venv`, delete `.venv` and create it again.
- **`error: externally-managed-environment`** (Linux, Homebrew): `pip` ran
  outside the virtual environment. Use `.venv/bin/python -m pip install -e .`.
- **pip compiles numpy, pandas or scipy** and stops with a compiler error
  (`Microsoft Visual C++ 14.0 or greater is required`, `gcc failed`): your
  Python is newer than the ready-made packages of those libraries. Install
  the previous Python version and create `.venv` again.
- **`Address already in use`** with `--port`: another program uses that
  port. Choose another, or leave `--port` out and the app picks a free one.
- **The page opens but the plots stay empty**: the page loads Plotly from a
  CDN, so the first load needs internet access.

## Projects

A project keeps a whole analysis under a name: the files with their own sensors
and processing steps, the concatenation order, the time markers, the spectra
settings, the selected curves and the figure style
(`data/projects/<name>.json`). Processed CSVs go to `data/processed/<project>/`, so two
projects never overwrite each other's results. A file in a subfolder gets the
folder in the name of its CSV (`dia1__ensaio_processado.csv`; `raw__dia1__…`
for a subfolder of `data/raw`), so two `ensaio.ASC` from different days do not
share one. Opening a project only shows the
saved state; "Processar" (or automatic reprocessing) writes the CSV.

*Saving and undoing.* With "Salvar sozinho" on (the default, remembered in
this browser), the project saves itself about 2 s after each change; the
header says "alterações…", "salvando…" or "salvo às 14:03" (a failed save
shows "erro ao salvar", click to retry). Switching projects or closing the
page saves what is pending first, without asking. The project name is saved
when you leave the field or press Enter, not at each letter, since saving
under another name makes a copy. A name already taken by another project is
refused, on the project screen and when saving, so a project never replaces
another. A project deleted while open is not saved again by itself. With "Salvar sozinho" off, "Salvar" (Ctrl+S) saves and the app
asks before leaving a project with unsaved changes.

The undo and redo buttons in the header (Ctrl+Z, Ctrl+Shift+Z or Ctrl+Y
outside text fields) undo and redo
changes to the project — files, steps, sensors, markers, figure style — up to
50 steps back to how it was when it was opened; changes less than half a
second apart (typing a value) count as one step, and the project name is not
part of it. Inside a text field, Ctrl+Z is the field's own undo.

## Language

The interface speaks Brazilian Portuguese (the default) and English. Switch
with **PT · EN** at the end of the header, or in the project dialog that opens
with the page. The choice is kept in this browser (`localStorage`, key
`braggflow.language`) and `<html lang>` follows it. Switching does not reload
the page or touch the project: status lines, tables, plots and card summaries
are redrawn in the new language.

- **Numbers** follow the interface language: `1.550,25` in Portuguese,
  `1,550.25` in English, in status lines, tables, plots and the CSVs the page
  builds (interval statistics, evolution). Those CSVs use
  `;` and a decimal comma in Portuguese, as Excel in Portuguese opens them,
  and `,` with a decimal point in English; the evolution CSV, made to be read
  back, has no thousands separator. Number fields are drawn by the
  browser in its own locale. The processed CSVs the server writes keep one
  format in both languages (decimal point, comma separator).
- **Figures** have their own language: "Idioma dos rótulos automáticos"
  ("Language of automatic labels") in the Figura tab sets the automatic axis
  labels and legends. A figure goes into a paper, so it does not change when
  the interface does.
- **Server messages** (errors, warnings, the processing report) come back in
  the interface language: the page sends `Accept-Language` with every
  request. Without that header (a script, `curl`) they are in Portuguese.
- **Names that are data** stay as they are in both languages: file names
  (`_processado.csv`, `estatisticas.csv`), the keys a project saves, and the
  names the reader gives to unlabelled traces ("Traço 1", shown as "Trace 1"
  in English).

This guide names controls by their Portuguese labels, as the interface shows
them by default.

## Tabs

**Séries temporais** — interrogator files. The sidebar follows the order of
the work: *1 · Arquivos*, *2 · Sensores* (names, allowed bands and K_T,
reusable as setups) and *3 · Etapas* (cleaning and sampling, filters and
conversion, each with its parameters). The plot shows the processed signal
over the raw one.

*Time in the file.* Under the file summary, "Tempo no arquivo" says how to
read the numbers of the time column. "automático" uses the unit in the header
(`Time [min]`, `Tempo (h)`, `Time [ms]`) or, without one, seconds, and shows
which it found ("automático (segundos)"). When that is wrong, choose
milissegundos, segundos, minutos or horas: the time axis, the duration and
the sampling rate follow, the processing report says so, and the project
keeps the choice per file. Times written as dates and hours are absolute,
so the choice does not apply to them.

A new project starts with every step off, so the first plot is the file as
it is: turn on the steps the analysis needs. Each sensor starts with the
name of its column without the unit (`CH_1 Sensor_1 [nm]` → `CH_1 Sensor_1`),
or with the name from the chosen setup. A new project does not inherit the
steps of the project open before it.

"Escolher janela e ordem pelos dados", under the
Savitzky-Golay fields, fills them from the signal itself: leave-one-out
cross-validation on the signal as it reaches the filter (after cleaning,
nulls, outliers and resampling) picks the window and order (2 or 4) that best
predict each sample from its neighbours, and the note gives the resulting
−3 dB cut-off in Hz. With resampling on, neighbouring samples are correlated
and the window tends to come out short; the note says so.

*Renaming a file.* The pencil next to a file in "1 · Arquivos" (Séries
temporais and Espectros) renames it on disk, in `data/raw` or
`data/uploads`: type the name without the extension, which stays the
original's; Enter renames, Esc gives up. Every saved project that uses the
file and its processed CSVs (one per project, with the JSON) follow the new
name, so nothing loses its link. A name already taken in the folder, or at
the root of the other data folder (both would write the same processed CSV),
is refused. The open project is saved first and opened again afterwards.

*Importing many files.* While files are sent and read, a progress notice at
the bottom of the page counts the batches ("Enviando 25 de 300") and then
says the files are being read, until the list appears.

*Joining files.* Several files of one run can be joined in the
"Concatenação" card, which appears once the project has two or more files.
While the card is open, the files checked in the list are one signal, in the
order of the card:
- every processing works on the join: changing a step, "Processar",
  "Baixar CSV", the measurements, the statistics and the automatic
  Savitzky-Golay;
- the sensors and steps on screen apply to all of them, and the project saves
  them in each file;
- the status reads "N arquivos juntos", and the CSV is
  `<first>_juntos_processado.csv`.

Checking, unchecking or moving a file reprocesses the join. Clicking a file
that is not checked shows it alone, and closing the card goes back to the
file selected in the list. "Processar marcados" still processes each checked
file on its own.

Shortcuts:
Ctrl+Enter processes, Ctrl+S saves the project.

*Hiding a column.* "ocultar" on a sensor row leaves that column out of
everything — processing, plot, processed CSV, measurements, statistics,
figure and the temperature-compensation reference — as if the file did not
have it. Hidden columns are grouped, collapsed, at the end of the Sensores
card ("N colunas ocultas"), where "mostrar" brings them back. The choice is
saved with the setup and the project, and the JSON of the processed CSV
records it (a `drop_channels` step and `hidden` in the setup).

*Markers* (instants that split the run, used by the figure and the interval
statistics) are made on the plot with the *Marcar* tool: a click adds one, and
dragging a marker line changes its instant. With the other tools a click adds
nothing, so zooming never leaves stray markers. They are listed, with label
and colour, in the "Marcações" panel under the plot, where they can also be
typed in. The same list moves to the "Marcações e eixos" card of the Figura
tab while that tab is open (for figures of series, in s, and of spectra, in
nm), so markers can be added, changed and removed there too; it is one list,
and a change in either tab shows in the other.

The toolbar above the plot chooses how to look at it (display only, the
processing does not change; the choice is remembered in this browser):

* *Canais separados* (default) — one panel per channel, each with its own y
  scale and the same time axis; *Mesmo gráfico* — all channels on one axis.
* *Relativo ao início* — each channel minus its first value.
* *Sinal bruto* — the signal before processing, underneath. The y scale follows
  the processed signal, so raw spikes do not flatten the curve.
* *Zoom* / *Medir trecho* / *Marcar* — what the mouse does. With *Medir trecho*, the
  dragged stretch gets, for every channel: mean, σ, min, max, peak to peak,
  drift (slope of a fitted line, per second), the value at the start and at
  the end (interpolated) and their difference. Computed on the whole
  processed signal, not on the decimated plot; "Copiar" puts the table on the
  clipboard for a spreadsheet; Esc clears it.

Plot shortcuts (outside text fields): 1 / 2 separate or same plot, D relative
to the start, B raw signal, M measure, A mark, Z zoom, Esc clear the
measurement.

**Temperature compensation** (last step of the Séries temporais pipeline) —
reference-grating method: each sensing FBG loses the thermal part measured by
the reference, `Δλ_comp = Δλ_s − (K_T,s/K_T,r)·Δλ_r`. Enter the thermal
sensitivity K_T (pm/°C) of every grating, the reference included, in the
Sensores card (it is saved with the setup and the project); a sensor without
K_T uses the "k padrão" of the step. It works on wavelength shifts, so turning
it on turns Δλ on too. The status details list the k used for each channel,
and the JSON records the K_T values.

**Espectros** — optical spectra (OSA, or spectrometers such as OceanView
exports with or without header), from one file to hundreds.

*Files.* "Importar pasta" (or dropping a folder on the empty page) sends a
whole folder at once, kept as `data/uploads/<folder>/`; files of other types
in it (notes, photos) are left out without an error. A file with the name of
one already sent, but other content, goes in as `nome (2).ext` instead of
replacing it. A subfolder of
`data/raw` or `data/uploads` shows up as one button, "N arquivo(s) ·
adicionar todos", and as a group in "Adicionar arquivos ao projeto", which
also has a name filter. The project list is sorted by name (01, 02… 10),
counts the spectra and gets a filter when it grows; adding many files draws
the list once and opens only the first.

*Preparation.* "Mesmo preparo para todos os espectros" (on by default) makes
the sidebar edit one preparation used by every file of the project — the
usual case for a series from the same experiment. Turned off, each file gets
a copy and is prepared on its own ("Aplicar este preparo a todos" copies the
selected one). The source and dark files are shown as they are, without being
converted with themselves. The source and dark lists only offer spectra of
the project: add those files to the project first. One chosen before, from
outside the project, stays chosen and is marked "(fora do projeto)". The preparation is applied in this order:

1. *Transmission (raw data)*, optional (the card stays closed, and says "não
   usada", until a source or a dark is chosen): choose the source spectrum R and/or
   the background (dark) D among the spectra of the project; the sample S
   becomes `T = (S − D)/(R − D)` (%, 0–1, dB or absorbance), `S/R` without
   dark, or `S − D` without source. Left empty, the spectrum is analysed as
   it is — raw counts, or transmission already computed by the spectrometer.
2. Wavelength window, smoothing (Savitzky-Golay or moving average).
   "Escolher a janela pelos dados" picks the window (and the order, for
   Savitzky-Golay) the same way, on the open spectrum cropped and not yet
   smoothed, and gives it in points and in nm.
3. *Remove trend*: subtracts a polynomial (degree 0–4) fitted to the window,
   so shallow valleys on a sloping baseline (LMR, SPR, fringes) stand out.
4. Normalisation and vertical offset.

The spectrum plot marks the extrema of the kind the evolution tracks
(valleys or peaks), the ones "Marcar no gráfico" snaps to. There is no
separate peaks-and-valleys step: the evolution measures every extremum of
every spectrum, with the detection set in its own card (below).

*Evolução entre arquivos* (under the spectrum plot) follows a valley (or
peak) across the spectra of the project, in acquisition order (header `Date:`
or time in the file name). Source and dark files, and files taken out of the
evolution, are left out. Modes:

* *perto do λ de referência* — the valley you want: "Marcar no gráfico" and a
  click on it in the spectrum plot (the click goes to the nearest detected
  valley), or type λ. Each file keeps the valley nearest the search centre,
  within "Janela ±" nm (empty: no limit). With "seguir a deriva" the centre
  moves to the valley found in the previous file, so a resonance that shifts
  more than the window along the run (air → water → glycerol) is not lost;
  without it, the search stays at λ ref. The plot shows λ ref (dashed line),
  the window where the search looked in that file, and a ring on the valley
  found.
* *o mais proeminente* — the main resonance of each file.
* *todos os do 1º arquivo* — one track per valley of the first file, each
  keeping the nearest valley of the next file up to a maximum jump.

"Posição" sets the λ of each point: *ajuste no fundo* (default) is the vertex
of a parabola fitted to the points within ⅓ of the width on each side of the
valley, which uses tens of points and is several times less noisy than the
*vértice* of 3 points on broad valleys (LMR, SPR); *centroide* is the centre
of mass above half depth; *ajuste gaussiano* and *ajuste lorentziano* are the
centre of that curve fitted to the same region (a weighted parabola through
the logarithm or the inverse of the depth, with no iteration), for valleys or
peaks with that shape; *centro da largura* is the midpoint between the two
crossings of the half-depth level, which ignores the bottom and suits flat or
saturated valleys, but is noisier than the fits. All of them assume a flat
baseline around the valley: on a sloping one, turn on "remover tendência".
Where the chosen technique gives no result (a valley too shallow or cut by
the edge of the spectrum has no width), the 3-point vertex is used and a
warning says in how many points.

The "?" in the title of the card opens the explanation of every field, with
each technique and when to use it.

Clicking a point of the evolution opens that spectrum above; the arrow buttons walk through
the files in evolution order, and "Tirar da evolução" leaves an outlier out
(the file stays in the project, struck through in the list; "Devolver todos"
brings them back).

*Detecção*, in the evolution card, sets how the extrema of each spectrum are
found: the minimum prominence (empty: 5% of the spectrum's range), the
minimum distance between extrema and the intensity scale (linear, with the
FWHM at half prominence, or dB/dBm, with the 3-dB band). They are part of
the spectrum preparation, so they follow "Mesmo preparo para todos" and are
saved with it.

*Selecionar trecho* and a drag on the evolution plot pick a range. Under the
plot, for each track and in the quantity of the y axis, come the number of
points, the mean, the standard deviation, the minimum and maximum, the change
across the range and the drift (per minute, or per spectrum on the file
axis), measured by the server with `selection_statistics`, the same as a
stretch of the Séries temporais tab (`/api/spectra/evolution/stats`, the end
of the range included). The plot shows the mean as a dotted line and the
band of ± one standard deviation. The range stays through a recalculation
(another preparation or detection) and is measured again; changing the x axis
clears it. The files of the range can also leave the evolution ("Tirar da
evolução") or the project ("Remover do projeto"; they stay in `data/`), both
undone with Ctrl+Z; Esc cancels the selection. Files that cannot be read are skipped with a warning
instead of stopping the calculation, and so are files without a valley in the
window (an empty point). The prepared spectra and their valleys are cached by
file, preparation, source and dark: changing λ ref, the window, the mode or
the position technique recomputes thousands of files in a fraction of a
second, and changing the preparation does not read the files again (the
spectra read stay in memory, up to 256 MB). Plot λ, Δλ to the first file,
intensity, depth or width against elapsed time or file order; a table with
every value; "Fazer figura" opens it in the Figura tab.

"Baixar CSV" saves `evolucao_espectros.csv`, made to be read back: elapsed
time in seconds in the first column (`Time [s]`; without acquisition times,
`Time` is the spectrum number), then λ, Δλ, intensity, depth (or height) and
FWHM of each track with full precision, no thousands separator and the unit
in brackets (`λ [nm]`), and at the end the file, the recording time and the
event as text. Imported in the Séries temporais tab, it is a time series:
each quantity is a channel, so the steps, statistics and markers of that tab
work on the evolution too.

*Eventos* (medium changes, injections…): with "Marcar evento" on, a click on
the evolution plot marks an event there and dragging a line moves it (Esc
ends); after each click the cursor goes to its label, so marking "Ar",
"Água", "Glicerina" is click, type, click, type. "+ adicionar" puts one at
the spectrum in focus. The list under the plot edits the time (HH:MM:SS),
label and colour. An event is stored by its acquisition instant, not by the
time since the first spectrum, so it stays put when the first spectrum is
left out or an earlier file is added. The table and the CSV get an "Evento"
column with the last event before each spectrum. Marking needs the
acquisition time of the files (header `Date:` or time in the name).

All of it — the common preparation, λ ref, window, mode, the files left out
and the events — is saved with the project.

**Interval statistics** (Séries temporais, under the markers) — for every
channel of the processed signal on the plot: mean, deviation, extremes, drift,
noise and steady-state mean of each interval between markers, the difference
to the previous (or first) interval, and the step at each marker. Recomputed
when the markers, the processing or the "relative to the start" view change;
CSV export.

**Calibração** — the sensitivity of a sensor from stretches measured in the
other tabs. In *Séries temporais*, select a stretch on the plot; in
*Espectros*, use "Selecionar trecho" on the evolution; then click "Enviar
para calibração". The stretch becomes a row of the table with the mean,
standard deviation and number of samples of every channel or track, as the
server measured them (a snapshot: reprocessing the file later does not change
the row). Next to it, type the reference x (refractive index, temperature,
concentration…; Enter goes to the next row). "Linha digitada" adds a row with
a typed y instead of a stretch.

"Canal ou trilha" chooses which curve of the rows is fitted. With "Subtrair a
linha de base" on, the mean of the row marked as *Base* (the first by
default) is subtracted from every row, so that row is 0 and y is the change
from it (Δλ); off, the absolute means are fitted. The baseline only moves the
intercept: the slope and R² are the same either way. A row without x, or
without the chosen curve, stays in the table, greyed out, and is left out of
the fit. Rows in different units of y are not mixed.

In *2 · Ajuste*, choose a line, parabola or cubic and, optionally, the names
of x and y and the unit of x. The plot shows each row's mean with ± one
standard deviation and the fitted curve; below it come the equation, R²,
adjusted R², the standard deviation of the residuals, the number of points and
each coefficient with its standard error and unit (for a line, the slope is
the sensitivity in y-unit per x-unit). The fit is ordinary least squares on
the means (`braggflow.calibration`); the rows, x values, baseline, curve,
degree and names are saved with the project.

**Figura** — publication figures from processed CSVs, spectra or the
evolution of a valley between spectra. With *Evolução entre espectros*, each
track is a curve; "Grandeza no eixo Y" (λ, Δλ, intensity, depth, width) is
the same choice as the y axis of the Espectros tab, x is the time since the
first spectrum in the chosen unit (or the spectrum number), and the vertical
lines are the events of the evolution — listed in the *Dados* card, where
their label, colour and time can be changed too (the markers of the
Séries temporais tab are not used here). The sidebar
starts with what changes the figure the most, *Estilo e tamanho* (saved
style, size preset — IEEE, Elsevier, A4, slide —, font and base size), then
*Dados*, *Curvas*, *Figura* and *Marcações e eixos*. Each card shows a
summary in its title, so closed cards can be read without opening them; a
blue dot marks every option that differs from the loaded style (or the
default), the card title counts them, and "Restaurar este cartão" brings that
card back. The search box at the top filters the options by name or section
("fonte", "legenda", "tick"; Enter jumps to the first, Esc clears). "Ajustar à
tela" shows the whole figure; "Copiar figura" puts it on the clipboard as a PNG
(export resolution, up to 300 dpi) for slides and documents; "Baixar figura"
exports PDF/PNG/SVG/EPS/TIFF.

**Errors and keyboard.**
- **Refused values.** A value the processing would refuse is marked at its
  field, with the reason right under it, and nothing is sent. Examples are an
  even Savitzky-Golay window, a value below a field's minimum, or a search
  window ≤ 0. The status bar names the field to fix.
- **Failed runs.** When a run fails, the plot keeps its last good result under
  a "Desatualizado" badge until the next success.
- **Errors from the server.** They appear fixed under the header; × or Esc
  closes them.
- **Shortcuts.** They are shown on the plot tools (1, 2, Z, M, A). The tabs
  move with the arrow keys, and ← and → step through the spectra in
  Espectros.
- **Status bar.** It reads like an instrument: the values with their unit,
  and at the end the CSV's state ("CSV salvo", or "CSV ainda não gravado" while
  you only preview).
- **Visual system.** It is recorded in `DESIGN.md`.

## For developers

`braggflow.webapp.app.create_app(data_dir=None)` builds an app with its own
data folder and read caches (`braggflow.webapp.state`), so tests or two
instances never share them; `braggflow-web` calls it. The processing options
sent by the page are run by `braggflow.recipe.run_recipe`, the same function
behind `braggflow process`.

```python
from braggflow.webapp.app import create_app

app = create_app("/path/to/data")
client = app.test_client()
client.get("/api/files").get_json()
```

The page is `templates/index.html` (markup only), `static/css/app.css` and
the ES modules in `static/js/`, loaded straight by the browser — no Node, no
build step. `main.js` is the entry point; the modules are:

| Module | What |
|---|---|
| `i18n.js` | the interface language: `t()`, number formatting, the `data-i18n*` attributes and the PT · EN switch; imports only `strings.js` |
| `strings.js` | every text of the page, in Portuguese and English (JSON after `export default`) |
| `core.js` | `$`, error bar, `setText` and `setReadout`, the `fetch` wrapper (it adds `Accept-Language`) and the server version check; imports only `i18n.js` |
| `state.js` | files of the project and what each one keeps; `shared`, the variables read and changed by more than one module |
| `series.js` | Séries temporais tab: processing options, sensors, setups, file list, plot, processing (one, batch, joined), concatenation |
| `spectra.js` | Espectros tab: preparation (common or per file), plot, evolution of a valley (detection, λ ref, range statistics) |
| `viz.js` | Figura tab: data sources, styles (changed options, card summaries, search), markers, figure, copy |
| `calibration.js` | Calibração tab: the rows sent from Séries temporais and Espectros, typed x, baseline, the fit request, plot and coefficients |
| `analysis.js` | interval statistics under the Séries temporais plot |
| `projects.js` | project screen, adding/removing files, save, open, delete, autosave, undo/redo history, unsaved-changes dialog |
| `tabs.js` | switching tabs |
| `main.js` | events that cross tabs (sidebar, keyboard shortcuts) and startup |

A variable that another module must **reassign** goes in `shared` (an
imported `let` is read-only for the importer). Keep `core.js` importing only
`i18n.js`, and `i18n.js` only `strings.js`: the other modules use `$` and `t`
while loading. `API_BUILD` in `core.js` must match the one in `app.py`.

*Texts.* Every visible string lives in `static/js/strings.js` under a key,
with `pt` and `en` (a `[one, many]` pair where the English plural differs).
The HTML keeps its Portuguese, which is the first paint, and marks each text
with `data-i18n="key"` (the element's text; icons, fields and key caps inside
it stay), `data-i18n-html` (text with `<em>`, `<sub>` or `<kbd>`), or
`data-i18n-title`, `-placeholder`, `-aria-label` and `-alt`. Modules call
`t("key", { name })`; a number in `{name}` comes out in the interface
language, and `{name:2}` limits it to 2 decimals. Text written into the page
goes through `setText(el, key, vars)` or `setReadout`, so it is translated
again when the language changes; a module that draws tables or plots
registers its redraw with `onLanguageChange`. `tests/test_i18n.py` checks
that every key the page uses exists in both languages with the same
placeholders, and that no text is left unused. English copy follows the
design rules: sentence case, plain verbs, and units and symbols as they are
(λ, nm, Δλ, FWHM, K_T, pm/°C).

Server messages live in `braggflow/i18n.py`: `tr(key, **values)`, with
`num()` and `count()` for numbers in the message's language and `field()` for
the names of option fields. The language is a context variable; the web app
sets it for each request from `Accept-Language`, and everywhere else
(`braggflow process`, scripts) it is Portuguese. `with use_language("en"):`
sets it for a block.

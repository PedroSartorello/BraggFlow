# Web app

Full module table and developer notes: `docs/webapp.md` ("For developers").

## How the page is built

- **The server computes, the page shows.** Every number derived from data
  (processing, statistics, peaks, evolution) comes from a route in `app.py`
  that calls the library, usually through `braggflow.recipe.run_recipe`.
  The page formats and plots; it never reimplements a calculation.
- **No build step.** `templates/index.html` is markup only; behaviour lives in
  the ES modules of `static/js/` (entry point `main.js`) and styles in
  `static/css/app.css`. The browser loads them as they are.
- **Load order is a layer cake.** `strings.js` → `i18n.js` → `core.js` are
  loaded before everything else and import nothing beyond the layer below,
  because every other module calls `$` and `t` while loading. The feature
  modules (`series`, `spectra`, `calibration`, `viz`, `analysis`, `projects`,
  `tabs`) import each other, so they only use each other's exports inside
  functions, never at the top level.
- **Shared state has one home.** Data that more than one module reads or
  reassigns lives in `state.js` (`shared`, `seriesState`, `spectraState`…),
  since an imported `let` is read-only for the importer.
- **The page and the server agree on a version.** `API_BUILD` exists in both
  `app.py` and `core.js`; the page shows an error when they differ.

## How to add…

- **A visible text:** a key in `static/js/strings.js` with `pt` and `en`
  (`[one, many]` when the English plural differs). In markup use
  `data-i18n` (or `-html`, `-title`, `-placeholder`); in code use `t()` or
  `setText`. Numbers on screen use the language's separators (`numberLocale()`).
- **A server message:** a key in `MESSAGES` of `braggflow/i18n.py` with `pt`
  and `en`, returned as `jsonify({"error": tr("key", ...)})` with a 4xx code.
- **A processing option:** an input with `data-opt="section.field"` in the
  step card of `index.html` (collected and restored by `series.js`) and the
  matching section in `run_recipe`. The option then reaches the CLI too.
- **A route:** inside `create_app`. Paths sent by the page go through
  `_resolve_data_file`, new file names through `_safe_name`. A response whose
  shape changes incompatibly bumps `API_BUILD` in `app.py` and `core.js`
  together.
- **A download:** build a `Blob` and call `saveBlob(blob, name)` from
  `core.js`; spreadsheet tables go through `toCsv`.
- **A helper used by several modules:** in `core.js` if it needs only `$`
  and `t`, otherwise in the module that owns the concept.

## Checking a change

- Routes: `tests/test_webapp.py`; its `webapp` fixture gives each test its
  own data folder (`create_app(tmp_path / "data", create=False)`).
- Texts: `tests/test_i18n.py` checks that every key used exists in both
  languages with the same placeholders.
- Page flows: `tests/e2e/` (Playwright); a bug fixed in the page gets a test
  there that fails without the fix.
- Look at the result in the `braggflow-web` preview before calling it done.

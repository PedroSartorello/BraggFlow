import io
import json
from pathlib import Path

import numpy as np
import pytest

import braggflow.webapp
from braggflow.io.processed import read_metadata
from braggflow.webapp.app import API_BUILD, create_app

WEBAPP = Path(braggflow.webapp.__file__).parent


@pytest.fixture
def webapp(tmp_path):
    data = tmp_path / "data"
    app = create_app(data, create=False)        # pasta e caches só deste teste

    raw = data / "raw"
    raw.mkdir(parents=True)
    rng = np.random.default_rng(0)
    lines = ["Time [s]\tCH_1 Sensor_1 [nm]\tCH_2 Sensor_1 [nm]"]
    for i in range(500):
        a = 1550.0 + rng.normal(0, 0.002)
        b = 1545.0 + rng.normal(0, 0.002)
        if i in (100, 101):
            a = 0.0
        if 300 <= i < 320:
            b += 0.9                       # peak jump
        t = i / 50 + (0.004 if i % 7 == 0 else 0.0)   # timestamp jitter
        lines.append(f"{t:.3f}\t{a:.6f}\t{b:.6f}".replace(".", ","))
    (raw / "ensaio.ASC").write_text("\n".join(lines) + "\n", encoding="utf-8")

    app.config["TESTING"] = True
    return app.extensions["braggflow"].data, app.test_client()


SENSORS = [
    {"channel": "CH_1 Sensor_1 [nm]", "name": "S1", "band_min": "1548", "band_max": "1552"},
    {"channel": "CH_2 Sensor_1 [nm]", "name": "S2", "band_min": "1543", "band_max": "1547"},
]


def _process_options(**overrides):
    options = {
        "file": "data/raw/ensaio.ASC",
        "sensors": SENSORS,
        "cleaning": {"enabled": True, "zeros": True, "bands": True,
                     "jump_threshold": "0.1", "jump_duration": ""},
        "timebase": {"enabled": True, "duplicates": "mean", "resample": True,
                     "fs": "", "max_gap": ""},
        "nulls": {"enabled": True, "strategy": "linear"},
        "savgol": {"enabled": True, "window_length": "11", "polyorder": "2"},
    }
    options.update(overrides)
    return options


def _process(client, **overrides):
    return client.post("/api/process", json=_process_options(**overrides))


def test_channels_endpoint_reports_nominal_and_fs(webapp):
    _, client = webapp
    data = client.get("/api/channels?file=data/raw/ensaio.ASC").get_json()
    assert data["channels"] == ["CH_1 Sensor_1 [nm]", "CH_2 Sensor_1 [nm]"]
    assert data["nominal"]["CH_1 Sensor_1 [nm]"] == pytest.approx(1550.0, abs=0.01)
    # Nome inicial dos sensores: o da coluna, sem nomes inventados
    assert data["defaults"]["CH_1 Sensor_1 [nm]"] == "CH_1 Sensor_1"
    assert data["time_unit_detected"] == "s"                     # "Time [s]" no cabeçalho
    assert data["fs"] == pytest.approx(50.0)
    assert data["n_samples"] == 500


def test_process_cleans_resamples_and_saves_with_metadata(webapp):
    dados, client = webapp
    resp = _process(client)
    data = resp.get_json()
    assert resp.status_code == 200, data

    assert data["channels"] == ["S1", "S2"]
    assert data["units"] == {"S1": "nm", "S2": "nm"}
    assert "Limpeza: S1 2 (0,4%), S2 20 (4%)" in data["report"]
    assert any(r.startswith("Reamostrado a 50 Hz") for r in data["report"])
    assert not data["warnings"]
    assert max(data["signals"]["S2"]) < 1545.1, "peak jump must be removed"

    csv = dados.processed / "ensaio_processado.csv"
    assert csv.read_text(encoding="utf-8").splitlines()[0] == "Time [s],S1 [nm],S2 [nm]"
    meta = read_metadata(csv)
    assert meta["sampling"]["uniform"] is True
    assert [c["name"] for c in meta["channels"]] == ["S1", "S2"]
    assert not list(dados.processed.glob("*.tmp"))


def test_filters_warn_about_remaining_invalid_readings(webapp):
    _, client = webapp
    resp = _process(client, timebase={"enabled": False}, nulls={"enabled": False})
    warnings = resp.get_json()["warnings"]
    assert any("inválida" in w for w in warnings)


def test_incomplete_band_is_rejected(webapp):
    _, client = webapp
    sensors = [dict(SENSORS[0], band_max=""), SENSORS[1]]
    resp = _process(client, sensors=sensors)
    assert resp.status_code == 400
    assert "Banda incompleta" in resp.get_json()["error"]


def test_setup_save_list_and_load(webapp):
    _, client = webapp
    resp = client.post("/api/setups", json={"setup_name": "Bancada 1", "sensors": SENSORS})
    assert resp.get_json() == {"name": "Bancada 1"}
    assert client.get("/api/setups").get_json() == {"setups": ["Bancada 1"]}

    setup = client.get("/api/setups/Bancada 1").get_json()
    assert setup["sensors"][0] == {"channel": "CH_1 Sensor_1 [nm]", "name": "S1",
                                   "nominal_wavelength": None, "band": [1548.0, 1552.0],
                                   "temp_sensitivity": None, "hidden": False}
    assert client.get("/api/setups/..%2Fsecret").status_code == 404


def test_visualization_reads_units_and_builds_figure(webapp):
    _, client = webapp
    _process(client, delta_lambda={"enabled": True, "baseline_samples": "20"})

    info = client.get("/api/processed-channels?file=data/processed/ensaio_processado.csv").get_json()
    assert info == {"channels": ["S1", "S2"], "units": {"S1": "nm", "S2": "nm"},
                    "quantities": {"S1": "wavelength_shift", "S2": "wavelength_shift"}}

    resp = client.post("/api/figure", json={"file": "data/processed/ensaio_processado.csv",
                                            "channels": ["S1", "S2"]})
    assert resp.status_code == 200 and resp.get_json()["image"]


def test_download_csv_has_units(webapp):
    _, client = webapp
    resp = client.post("/api/download", json={"file": "data/raw/ensaio.ASC", "sensors": SENSORS})
    assert resp.status_code == 200
    assert resp.data.decode().splitlines()[0] == "Time [s],S1 [nm],S2 [nm]"


def test_savgol_window_and_order_come_from_the_data(webapp):
    _, client = webapp
    resp = client.post("/api/savgol/auto", json=_process_options())
    data = resp.get_json()
    assert resp.status_code == 200, data
    assert data["window"] % 2 == 1 and data["window"] > data["order"] and data["order"] in (2, 4)
    assert data["fs"] == pytest.approx(50.0, rel=0.01) and 0 < data["cutoff_hz"] < 25   # fixture a 50 Hz
    assert "reamostragem" in data["warnings"][0], "o fixture reamostra: o aviso explica o viés"
    sem = client.post("/api/savgol/auto", json=_process_options(
        timebase={"enabled": True, "duplicates": "mean"})).get_json()
    assert sem["warnings"] == []


def test_spectrum_smoothing_window_comes_from_the_data(webapp, spectrum_file):
    _, client = webapp
    sg = client.post("/api/spectra/smoothing-auto", json={
        "file": spectrum_file, "settings": {"smooth_method": "savgol", "smooth_window": "99"}}).get_json()
    assert sg["method"] == "savgol" and sg["window"] % 2 == 1 and sg["order"] in (2, 4)
    assert sg["window_nm"] == pytest.approx(sg["window"] * 0.02, rel=0.01)   # passo de 0,02 nm do fixture
    media = client.post("/api/spectra/smoothing-auto", json={
        "file": spectrum_file, "settings": {"smooth_method": "moving_average"}}).get_json()
    assert media["method"] == "moving_average" and media["order"] == 0


def test_download_reuses_the_last_processing(webapp, monkeypatch):
    import braggflow.webapp.app as app_module

    _, client = webapp
    chamadas = []
    original = app_module.run_recipe
    monkeypatch.setattr(app_module, "run_recipe", lambda *a, **k: chamadas.append(1) or original(*a, **k))
    processado = _process(client).get_json()
    csv = client.post("/api/download", json=_process_options()).data.decode()
    assert len(chamadas) == 1, "o download não processa de novo"
    assert len(csv.splitlines()) == processado["n_samples"] + 1


def test_only_this_page_is_answered(webapp):
    _, client = webapp
    assert client.get("/api/projects").status_code == 200
    # DNS rebinding: um domínio que aponta para 127.0.0.1 chega com outro Host
    resp = client.get("/api/projects", base_url="http://ataque.example:5000")
    assert resp.status_code == 403 and "só atende a própria página" in resp.get_json()["error"]
    # Um formulário de outro site enviando um arquivo
    arquivo = lambda: {"file": (io.BytesIO(b"500\t1\n"), "a.txt")}
    assert client.post("/api/upload", headers={"Origin": "http://ataque.example"}, data=arquivo()).status_code == 403
    assert client.post("/api/upload", headers={"Origin": "http://localhost"}, data=arquivo()).status_code == 200


def test_preview_does_not_overwrite_saved_result(webapp):
    dados, client = webapp
    _process(client)
    csv = dados.processed / "ensaio_processado.csv"
    saved = csv.read_bytes()

    resp = _process(client, save=False, cleaning={"enabled": False})
    assert resp.get_json()["processed_file"] is None
    assert csv.read_bytes() == saved


def test_figure_endpoint_uses_style_and_reports_size(webapp):
    _, client = webapp
    _process(client)
    style = {"figure": {"width": "8.89", "height": "6", "unit": "cm"},
             "export": {"preview_dpi": "100", "dpi": "300"},
             "channels": {"S1": {"label": "Grade 1", "color": "#aa0000"}}}
    resp = client.post("/api/figure", json={"file": "data/processed/ensaio_processado.csv",
                                            "channels": ["S1"], "style": style})
    data = resp.get_json()
    assert resp.status_code == 200, data
    assert data["info"]["width_cm"] == pytest.approx(8.89, abs=0.01)
    assert data["info"]["width_px"] == round(8.89 / 2.54 * 300)


def test_figure_endpoint_rejects_invalid_style(webapp):
    _, client = webapp
    _process(client)
    resp = client.post("/api/figure", json={"file": "data/processed/ensaio_processado.csv",
                                            "style": {"figure": {"width": "-1"}}})
    assert resp.status_code == 400
    assert "Largura da figura" in resp.get_json()["error"]


@pytest.mark.parametrize("fmt, mimetype", [("tiff", "image/tiff"), ("eps", "application/postscript")])
def test_figure_download_format_from_style(webapp, fmt, mimetype):
    _, client = webapp
    _process(client)
    resp = client.post("/api/figure/download", json={
        "file": "data/processed/ensaio_processado.csv",
        "style": {"export": {"format": fmt, "dpi": 100}}})
    assert resp.status_code == 200
    assert resp.mimetype == mimetype
    assert resp.headers["Content-Disposition"].endswith(f"ensaio_figura.{fmt}")


def test_figure_options_and_styles_roundtrip(webapp):
    _, client = webapp
    options = client.get("/api/figure/options").get_json()
    assert options["style"]["figure"]["layout"] == "stacked"
    assert "publicacao" in options["palettes"] and options["fonts"]

    style = {"figure": {"font_size": 9}, "channels": {"S1": {"color": "#112233"}}}
    assert client.post("/api/styles", json={"name": "Artigo IEEE", "style": style}).get_json() == {"name": "Artigo IEEE"}
    assert client.get("/api/styles").get_json() == {"styles": ["Artigo IEEE"]}
    saved = client.get("/api/styles/Artigo IEEE").get_json()
    assert saved["style"]["figure"]["font_size"] == 9
    assert saved["style"]["channels"]["S1"]["color"] == "#112233"

    bad = client.post("/api/styles", json={"name": "x", "style": {"legend": {"ncol": "0"}}})
    assert bad.status_code == 400
    assert client.get("/api/styles/nao-existe").status_code == 404


# ── projetos ──────────────────────────────────────────────────────────────────

PROJECT = {
    "name": "Ensaio 1",
    "file": "data/raw/ensaio.ASC",
    "sensors": [{"channel": "CH_1 Sensor_1 [nm]", "name": "S1", "band": ["1548", "1552"]},
                {"channel": "CH_2 Sensor_1 [nm]", "name": "S2", "band": None}],
    "processing": {"cleaning": {"enabled": True, "jump_threshold": "0.1"},
                   "nulls": {"enabled": True, "strategy": "linear"}},
    "markers": [{"time": "5", "label": "N2", "color": "#4682B4"}],
    "channels": ["S1"],
    "style": {"figure": {"layout": "combined", "width": "9"}},
}


def test_project_save_list_open_and_delete(webapp):
    dados, client = webapp
    saved = client.post("/api/projects", json=PROJECT).get_json()
    assert saved["name"] == "Ensaio 1" and saved["n_markers"] == 1

    listed = client.get("/api/projects").get_json()["projects"]
    assert [p["name"] for p in listed] == ["Ensaio 1"]
    assert listed[0]["file"] == "data/raw/ensaio.ASC"

    project = client.get("/api/projects/Ensaio 1").get_json()
    assert project["markers"] == [{"time": 5.0, "label": "N2", "color": "#4682B4"}]
    assert project["channels"] == ["S1"]
    assert project["sensors"][0]["band"] == [1548.0, 1552.0]
    assert project["processing"]["nulls"] == {"enabled": True, "strategy": "linear"}
    assert project["style"]["figure"]["layout"] == "combined"

    # A figura e o processamento aceitam o que o projeto guardou
    assert _process(client, sensors=[
        {"channel": s["channel"], "name": s["name"],
         "band_min": (s["band"] or ["", ""])[0], "band_max": (s["band"] or ["", ""])[1]}
        for s in project["sensors"]], **project["processing"]).status_code == 200

    assert client.delete("/api/projects/Ensaio 1").get_json() == {"deleted": "Ensaio 1"}
    assert client.get("/api/projects").get_json() == {"projects": []}
    assert client.delete("/api/projects/Ensaio 1").status_code == 404


def test_project_keeps_creation_date_when_replaced(webapp):
    _, client = webapp
    created = client.post("/api/projects", json=PROJECT).get_json()["created"]
    assert client.get("/api/projects/Ensaio 1").get_json()["created"] == created
    client.post("/api/projects", json={**PROJECT, "created": created, "description": "revisado"})
    updated = client.get("/api/projects/Ensaio 1").get_json()
    assert updated["created"] == created and updated["description"] == "revisado"


@pytest.mark.parametrize("nome", ["Ensaio 1", "Ensaio: 1"])      # "Ensaio: 1" vira o mesmo arquivo
def test_a_new_project_does_not_replace_another_with_the_same_name(webapp, nome):
    _, client = webapp
    client.post("/api/projects", json={**PROJECT, "description": "o original"})
    resp = client.post("/api/projects", json={**PROJECT, "name": nome, "description": "novo e vazio"})
    assert resp.status_code == 409 and "Já existe um projeto chamado Ensaio 1" in resp.get_json()["error"]
    assert client.get("/api/projects/Ensaio 1").get_json()["description"] == "o original"


def test_a_renamed_copy_gets_its_own_creation_date(webapp):
    _, client = webapp
    original = client.post("/api/projects", json={**PROJECT, "description": "o original"}).get_json()["created"]
    # Renomear grava uma cópia com o novo nome; a página manda a data do original
    copia = client.post("/api/projects", json={**PROJECT, "name": "Cópia", "created": original,
                                               "description": "a cópia"}).get_json()["created"]
    assert copia != original
    # Renomear o original para o nome da cópia não apaga a cópia
    resp = client.post("/api/projects", json={**PROJECT, "name": "Cópia", "created": original})
    assert resp.status_code == 409
    assert client.get("/api/projects/Cópia").get_json()["description"] == "a cópia"


@pytest.mark.parametrize("payload, message", [
    ({"name": "  "}, "nome"),
    ({"name": "x", "markers": [{"time": "abc"}]}, "Tempo inválido"),
    ({"name": "x", "style": {"legend": {"position": "nowhere"}}}, "Posição da legenda"),
])
def test_invalid_project_is_rejected(webapp, payload, message):
    _, client = webapp
    resp = client.post("/api/projects", json=payload)
    assert resp.status_code == 400 and message in resp.get_json()["error"]


def test_broken_project_file_does_not_break_the_list(webapp):
    dados, client = webapp
    client.post("/api/projects", json=PROJECT)
    (dados.projects / "quebrado.json").write_text("{isto não é json", encoding="utf-8")
    assert [p["name"] for p in client.get("/api/projects").get_json()["projects"]] == ["Ensaio 1"]
    assert client.get("/api/projects/quebrado").status_code == 404


# ── espectros ─────────────────────────────────────────────────────────────────

@pytest.fixture
def spectrum_file(webapp):
    """Exportação de OSA (UTF-16, sem cabeçalho, traço vazio no fim) em data/raw."""
    dados, _ = webapp
    lines = []
    for i in range(500):
        lines.append(f"CH 1\t{i + 1}\t{1510 + i * 0.02:.3f}\t{60 + (i % 9):.5f}".replace(".", ","))
    lines += [f"Subset 2\t{i + 1}\t\t" for i in range(500)]
    path = dados.raw / "AR.dat"
    path.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-16"))
    return "data/raw/AR.dat"


def test_file_list_reports_the_kind_of_each_file(webapp, spectrum_file):
    _, client = webapp
    files = {f["path"]: f["kind"] for f in client.get("/api/files").get_json()["files"]}
    assert files == {"data/raw/ensaio.ASC": "timeseries", "data/raw/AR.dat": "spectrum"}


def test_spectrum_traces_endpoint(webapp, spectrum_file):
    _, client = webapp
    data = client.get("/api/spectra/traces?file=" + spectrum_file).get_json()
    assert [t["name"] for t in data["traces"]] == ["CH 1"], "traço vazio descartado"
    trace = data["traces"][0]
    assert trace["key"] == "AR" and trace["n_points"] == 500
    assert trace["range"] == [1510.0, 1519.98]


def test_file_info_reports_detected_format(webapp, spectrum_file):
    _, client = webapp
    info = client.get("/api/file-info?file=" + spectrum_file).get_json()
    assert info["kind"] == "spectrum" and "utf-16" in info["format"]


def test_processing_a_spectrum_explains_the_mistake(webapp, spectrum_file):
    _, client = webapp
    resp = _process(client, file=spectrum_file, sensors=[])
    assert resp.status_code == 400
    assert "espectro" in resp.get_json()["error"]


def test_figure_from_spectra(webapp, spectrum_file):
    _, client = webapp
    options = {
        "source": "spectra",
        "spectra": [{"file": spectrum_file, "trace": "CH 1"}],
        "style": {"figure": {"layout": "combined", "width": "12"},
                  "data": {"smooth_window": "21", "x_min": "1512", "x_max": "1518"},
                  "channels": {"AR": {"label": "Ar", "color": "#2a78d6"}}},
    }
    resp = client.post("/api/figure", json=options)
    data = resp.get_json()
    assert resp.status_code == 200, data
    assert data["info"]["width_cm"] == pytest.approx(12.0, abs=0.01)

    download = client.post("/api/figure/download",
                           json={**options, "style": {**options["style"], "export": {"format": "png"}}})
    assert download.status_code == 200 and download.mimetype == "image/png"
    assert download.headers["Content-Disposition"].endswith("AR_figura.png")


def test_project_keeps_the_spectrum_selection(webapp, spectrum_file):
    _, client = webapp
    project = {**PROJECT, "name": "Espectros", "source": "spectra",
               "spectra": [{"file": spectrum_file, "trace": "CH 1"}], "channels": ["AR"]}
    assert client.post("/api/projects", json=project).status_code == 200
    saved = client.get("/api/projects/Espectros").get_json()
    assert saved["source"] == "spectra"
    assert saved["spectra"] == [{"file": spectrum_file, "trace": "CH 1"}]


def test_figure_combines_channels_from_two_processed_files(webapp):
    dados, client = webapp
    second = dados.raw / "ensaio2.ASC"
    second.write_bytes((dados.raw / "ensaio.ASC").read_bytes())
    _process(client)
    _process(client, file="data/raw/ensaio2.ASC")

    options = {
        "source": "series",
        "series": [{"file": "data/processed/ensaio_processado.csv", "channel": "S1"},
                   {"file": "data/processed/ensaio2_processado.csv", "channel": "S2"}],
        "style": {"figure": {"layout": "combined"},
                  "channels": {"ensaio · S1": {"label": "Antes"},
                               "ensaio2 · S2": {"label": "Depois"}}},
    }
    resp = client.post("/api/figure", json=options)
    assert resp.status_code == 200, resp.get_json()

    download = client.post("/api/figure/download", json=options)
    assert download.headers["Content-Disposition"].endswith("ensaio_figura.pdf")


def test_missing_channel_in_series_is_reported(webapp):
    _, client = webapp
    _process(client)
    resp = client.post("/api/figure", json={
        "source": "series",
        "series": [{"file": "data/processed/ensaio_processado.csv", "channel": "S9"}]})
    assert resp.status_code == 400
    assert "S9" in resp.get_json()["error"]


def test_spectrum_preview_applies_per_file_settings(webapp, spectrum_file):
    _, client = webapp
    resp = client.post("/api/spectra/preview", json={
        "file": spectrum_file,
        "settings": {"lambda_min": 1512, "lambda_max": 1516, "normalize": "minmax", "offset": 1},
    })
    data = resp.get_json()
    assert resp.status_code == 200, data
    trace = data["traces"][0]
    assert trace["key"] == "AR"
    assert min(trace["wavelength"]) >= 1512 and max(trace["wavelength"]) <= 1516
    assert min(trace["intensity"]) == pytest.approx(1.0)   # 0–1 deslocado de +1
    assert max(trace["intensity"]) == pytest.approx(2.0)


def test_spectrum_preview_reports_peaks_and_dips(webapp, spectrum_file):
    _, client = webapp
    data = client.post("/api/spectra/preview", json={
        "file": spectrum_file,
        "settings": {"find_max": True, "find_min": True, "max_peaks": 3},
    }).get_json()
    trace = data["traces"][0]
    tipos = {e["type"] for e in trace["extrema"]}
    assert tipos == {"max", "min"}, "o espectro do fixture oscila (dente de serra de 9 pontos)"
    assert trace["summary"]["n_max"] == 3 and trace["summary"]["n_min"] == 3
    assert all(1510 <= e["wavelength"] <= 1520 for e in trace["extrema"])
    assert trace["summary"]["global_max"]["intensity"] == pytest.approx(68.0)


def test_spectrum_preview_without_detection_has_no_extrema(webapp, spectrum_file):
    _, client = webapp
    trace = client.post("/api/spectra/preview", json={"file": spectrum_file}).get_json()["traces"][0]
    assert trace["extrema"] == []


def test_spectrum_settings_are_independent_per_file(webapp, spectrum_file):
    dados, client = webapp
    other = dados.raw / "H2O.dat"
    other.write_bytes((dados.raw / "AR.dat").read_bytes())

    options = {
        "source": "spectra",
        "spectra": [
            {"file": spectrum_file, "trace": "CH 1", "settings": {"normalize": "minmax"}},
            {"file": "data/raw/H2O.dat", "trace": "CH 1", "settings": {"offset": 5}},
        ],
        "style": {"figure": {"layout": "combined"}},
    }
    assert client.post("/api/figure", json=options).status_code == 200

    bad = client.post("/api/figure", json={**options, "spectra": [
        {**options["spectra"][0], "settings": {"normalize": "errado"}}]})
    assert bad.status_code == 400
    assert "[AR] Normalização" in bad.get_json()["error"]


def test_catman_descriptor_upload_points_to_the_data_file(webapp):
    """O .TSX do catman descreve o ensaio e não tem os dados dentro."""
    _, client = webapp
    descriptor = (
        "CATMAN TEST FILE\n"
        "Data file=Teste1_ar_comp_medida1.txt\n"
        "Default sample rate=50 Hz\n"
        "Number of samples default sample rate=104119\n"
        "Start time=15/09/2026 15:17:30\n"
    ).encode("utf-8")
    resp = client.post("/api/upload", data={"file": (io.BytesIO(descriptor), "Teste1.TSX")},
                       content_type="multipart/form-data")
    assert resp.status_code == 400
    error = resp.get_json()["error"]
    assert "não contém os dados" in error and "Teste1_ar_comp_medida1.txt" in error


def test_unsupported_extension_lists_what_is_accepted(webapp):
    _, client = webapp
    resp = client.post("/api/upload", data={"file": (io.BytesIO(b"x"), "dados.xyz")},
                       content_type="multipart/form-data")
    assert resp.status_code == 400
    assert ".asc" in resp.get_json()["error"]


def test_version_endpoint_matches_the_page(webapp):
    """A página compara este valor com o seu para avisar sobre servidor antigo."""
    dados, client = webapp
    data = client.get("/api/version").get_json()
    assert data["api_build"] == API_BUILD
    core = (WEBAPP / "static" / "js" / "core.js").read_text(encoding="utf-8")
    assert f'const API_BUILD = "{API_BUILD}"' in core


def test_project_with_empty_sensor_bands_is_saved(webapp):
    """Salvar de novo um projeto aberto mandava band=[null, null] e dava 500."""
    _, client = webapp
    project = {
        "name": "Reaberto",
        "file": "data/raw/ensaio.ASC",
        "series": [{"file": "data/raw/ensaio.ASC",
                    "sensors": [{"channel": "CH_1 Sensor_1 [nm]", "name": "S1",
                                 "band": [None, None], "nominal_wavelength": None}],
                    "processing": {"nulls": {"strategy": "linear"}}}],
    }
    resp = client.post("/api/projects", json=project)
    assert resp.status_code == 200, resp.get_json()
    assert client.get("/api/projects/Reaberto").get_json()["series"][0]["sensors"][0]["band"] is None


def test_malformed_project_answers_json_not_an_html_error_page(webapp):
    _, client = webapp
    resp = client.post("/api/projects", json={
        "name": "Quebrado",
        "series": [{"file": "data/raw/ensaio.ASC", "sensors": [{"name": "sem canal"}]}],
    })
    assert resp.status_code == 400
    assert resp.mimetype == "application/json"
    assert "Projeto inválido" in resp.get_json()["error"]


# ── estatísticas ──────────────────────────────────────────────────────────────

def _analysis(client, **overrides):
    options = {
        "source": "series",
        "series": [{"file": "data/processed/ensaio_processado.csv", "channel": "S1"}],
        "markers": [{"time": "4", "label": "N2"}, {"time": "7", "label": "CO2"}],
        "style": {"data": {"relative_first": False, "to_pm": False}},
        "analysis": {"settle_window": "1", "step_window": "1", "reference": "previous"},
    }
    options.update(overrides)
    return client.post("/api/analysis", json=options)


def test_analysis_reports_intervals_and_steps(webapp):
    _, client = webapp
    _process(client)
    data = _analysis(client).get_json()

    assert data["unit"] == "nm" and data["n_markers"] == 2
    curva = data["curves"][0]
    assert curva["key"] == "S1"
    assert [linha["label"] for linha in curva["intervals"]] == ["antes da 1ª marcação", "N2", "CO2"]

    primeiro = curva["intervals"][0]
    assert primeiro["n"] > 0 and primeiro["mean"] == pytest.approx(1550.0, abs=0.01)
    assert primeiro["delta"] is None, "o primeiro intervalo não tem referência"
    assert curva["intervals"][1]["reference"] == "antes da 1ª marcação"

    degraus = curva["steps"]
    assert [d["label"] for d in degraus] == ["N2", "CO2"]
    assert degraus[0]["step"] == pytest.approx(0.0, abs=0.01), "sinal sem degrau real"
    assert degraus[0]["before_n"] > 0 and degraus[0]["after_n"] > 0


def test_analysis_follows_the_figure_transformations(webapp):
    """Em pm e relativo ao início, as estatísticas mudam de escala junto."""
    _, client = webapp
    _process(client)
    data = _analysis(client, style={"data": {"relative_first": True, "to_pm": True}}).get_json()
    assert data["unit"] == "pm"
    assert abs(data["curves"][0]["intervals"][0]["mean"]) < 50


def test_analysis_without_markers_uses_the_whole_signal(webapp):
    _, client = webapp
    _process(client)
    data = _analysis(client, markers=[]).get_json()
    intervalos = data["curves"][0]["intervals"]
    assert len(intervalos) == 1 and intervalos[0]["label"] == "todo o sinal"
    assert data["curves"][0]["steps"] == []


def test_analysis_rejects_spectra_and_empty_selection(webapp, spectrum_file):
    _, client = webapp
    _process(client)
    resp = _analysis(client, source="spectra",
                     spectra=[{"file": spectrum_file, "trace": "CH 1"}])
    assert resp.status_code == 400 and "séries no tempo" in resp.get_json()["error"]

    vazio = _analysis(client, series=[])
    assert vazio.status_code == 400 and "curva" in vazio.get_json()["error"]


# ── concatenação ──────────────────────────────────────────────────────────────

@pytest.fixture
def segundo_arquivo(webapp):
    """Continuação do ensaio: mesmos canais, valores deslocados."""
    dados, _ = webapp
    linhas = ["Time [s]\tCH_1 Sensor_1 [nm]\tCH_2 Sensor_1 [nm]"]
    for i in range(300):
        linhas.append(f"{i / 50:.3f}\t{1550.5:.6f}\t{1545.5:.6f}".replace(".", ","))
    (dados.raw / "ensaio_parte2.ASC").write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return "data/raw/ensaio_parte2.ASC"


def test_processing_two_files_as_one_signal(webapp, segundo_arquivo):
    dados, client = webapp
    resp = _process(client, files=["data/raw/ensaio.ASC", segundo_arquivo],
                    timebase={"enabled": True, "duplicates": "mean", "resample": False})
    data = resp.get_json()
    assert resp.status_code == 200, data

    assert data["n_samples"] == 800, "500 amostras do primeiro mais 300 do segundo"
    assert data["joins"] == [pytest.approx(10.0, abs=0.01)]
    assert any("2 arquivos juntos" in linha for linha in data["report"])
    assert data["time"] == sorted(data["time"]), "o tempo segue crescendo na emenda"

    # o resultado sai num CSV próprio, sem sobrescrever o do primeiro arquivo
    assert data["processed_file"] == "data/processed/ensaio_juntos_processado.csv"
    meta = read_metadata(dados.processed / "ensaio_juntos_processado.csv")
    assert [fonte["file"] for fonte in meta["source"]] == ["ensaio.ASC", "ensaio_parte2.ASC"]
    assert meta["joins"] == [pytest.approx(10.0, abs=0.01)]


def test_joining_files_with_different_channels_is_refused(webapp, spectrum_file):
    dados, client = webapp
    outro = dados.raw / "outro.ASC"
    outro.write_text("Time [s]\tCH_9 Sensor_1 [nm]\n0\t1550,1\n0,02\t1550,2\n0,04\t1550,3\n",
                     encoding="utf-8")
    resp = _process(client, files=["data/raw/ensaio.ASC", "data/raw/outro.ASC"])
    assert resp.status_code == 400
    assert "mesmos canais" in resp.get_json()["error"]


def test_joined_download_is_named_after_the_first_file(webapp, segundo_arquivo):
    _, client = webapp
    resp = client.post("/api/download", json={
        "files": ["data/raw/ensaio.ASC", segundo_arquivo], "sensors": SENSORS})
    assert resp.status_code == 200
    assert resp.headers["Content-Disposition"].endswith("ensaio_juntos_processado.csv")


def test_concat_preview_says_where_each_file_lands(webapp, segundo_arquivo):
    _, client = webapp
    resp = client.post("/api/concat/preview",
                       json={"files": ["data/raw/ensaio.ASC", segundo_arquivo]})
    data = resp.get_json()
    assert resp.status_code == 200, data

    primeiro, segundo = data["parts"]
    assert primeiro["name"] == "ensaio.ASC" and primeiro["index"] == 0
    assert primeiro["start"] == 0 and primeiro["n_samples"] == 500
    assert segundo["start"] == pytest.approx(10.0, abs=0.01), "entra onde o primeiro parou"
    assert segundo["end"] == pytest.approx(15.98, abs=0.03), "5,98 s de sinal a partir daí"
    assert segundo["source"] == "sequência"
    assert data["joins"] == [pytest.approx(10.0, abs=0.01)]
    assert data["n_samples"] == 800
    assert data["total_duration"] == pytest.approx(15.98, abs=0.03)
    assert data["warnings"] == []
    assert primeiro["file"] == "data/raw/ensaio.ASC"


def test_concat_preview_matches_the_processed_signal(webapp, segundo_arquivo):
    """A prévia promete o mesmo que o processamento entrega."""
    _, client = webapp
    arquivos = ["data/raw/ensaio.ASC", segundo_arquivo]
    previa = client.post("/api/concat/preview", json={"files": arquivos}).get_json()
    processado = _process(client, files=arquivos,
                          timebase={"enabled": True, "duplicates": "mean", "resample": False}
                          ).get_json()
    assert previa["joins"] == pytest.approx(processado["joins"])
    assert previa["n_samples"] == processado["n_samples"]


def test_concat_preview_warns_about_different_sampling_rates(webapp):
    dados, client = webapp
    linhas = ["Time [s]\tCH_1 Sensor_1 [nm]\tCH_2 Sensor_1 [nm]"]
    for i in range(200):
        linhas.append(f"{i / 1000:.4f}\t1550,1\t1545,1")          # 1 kHz, não 50 Hz
    (dados.raw / "rapido.ASC").write_text("\n".join(linhas) + "\n", encoding="utf-8")

    data = client.post("/api/concat/preview", json={
        "files": ["data/raw/ensaio.ASC", "data/raw/rapido.ASC"]}).get_json()
    assert len(data["warnings"]) == 1
    aviso = data["warnings"][0]
    assert "taxas de amostragem diferentes" in aviso
    assert "50 Hz" in aviso and "1000 Hz" in aviso


def test_concat_preview_needs_two_files(webapp):
    _, client = webapp
    resp = client.post("/api/concat/preview", json={"files": ["data/raw/ensaio.ASC"]})
    assert resp.status_code == 400
    assert "dois ou mais" in resp.get_json()["error"]

    vazio = client.post("/api/concat/preview", json={"files": []})
    assert vazio.status_code == 400 and "Nenhum arquivo" in vazio.get_json()["error"]


def test_concat_preview_refuses_files_with_other_channels(webapp):
    dados, client = webapp
    (dados.raw / "outro.ASC").write_text(
        "Time [s]\tCH_9 Sensor_1 [nm]\n0\t1550,1\n0,02\t1550,2\n", encoding="utf-8")
    resp = client.post("/api/concat/preview", json={
        "files": ["data/raw/ensaio.ASC", "data/raw/outro.ASC"]})
    assert resp.status_code == 400 and "mesmos canais" in resp.get_json()["error"]


def test_project_remembers_the_join_option(webapp):
    _, client = webapp
    client.post("/api/projects", json={**PROJECT, "name": "Juntos", "join_series": True})
    assert client.get("/api/projects/Juntos").get_json()["join_series"] is True


# ── um CSV processado por projeto ─────────────────────────────────────────────

def test_processed_csv_goes_to_the_project_folder(webapp):
    dados, client = webapp
    data = _process(client, project="Ensaio A").get_json()
    assert data["processed_file"] == "data/processed/Ensaio A/ensaio_processado.csv"
    assert (dados.processed / "Ensaio A" / "ensaio_processado.csv").is_file()
    assert (dados.processed / "Ensaio A" / "ensaio_processado.json").is_file()
    assert not (dados.processed / "ensaio_processado.csv").exists()


def test_two_projects_do_not_overwrite_each_other(webapp):
    dados, client = webapp
    _process(client, project="Bruto")
    _process(client, project="Filtrado",
             moving_average={"enabled": True, "window": "25"})
    bruto = (dados.processed / "Bruto" / "ensaio_processado.csv").read_bytes()
    filtrado = (dados.processed / "Filtrado" / "ensaio_processado.csv").read_bytes()
    assert bruto != filtrado, "cada projeto mantém o próprio resultado"


def test_project_name_cannot_escape_the_processed_folder(webapp):
    dados, client = webapp
    data = _process(client, project="../../fora").get_json()
    salvo = dados.root.joinpath(*Path(data["processed_file"]).parts[1:]).resolve()
    assert dados.processed.resolve() in salvo.parents


def test_preview_does_not_write_and_reports_the_saved_csv(webapp):
    dados, client = webapp
    vazio = _process(client, project="P", save=False).get_json()
    assert vazio["processed_file"] is None and vazio["existing_file"] is None
    assert not (dados.processed / "P").exists(), "pré-visualizar não grava nada"

    _process(client, project="P")
    csv = dados.processed / "P" / "ensaio_processado.csv"
    antes = csv.stat().st_mtime_ns
    previa = _process(client, project="P", save=False).get_json()
    assert previa["processed_file"] is None
    assert previa["existing_file"] == "data/processed/P/ensaio_processado.csv"
    assert csv.stat().st_mtime_ns == antes


def test_new_project_does_not_claim_another_projects_csv(webapp):
    dados, client = webapp
    _process(client)                                   # CSV solto, de antes das pastas
    data = _process(client, project="Novo", save=False).get_json()
    assert data["existing_file"] is None


def test_opening_an_old_project_copies_its_loose_csvs(webapp):
    dados, client = webapp
    _process(client)                                   # CSV solto, de antes das pastas
    solto = dados.processed / "ensaio_processado.csv"
    original = solto.read_bytes()
    client.post("/api/projects", json=PROJECT)

    assert client.get("/api/projects/Ensaio 1").status_code == 200
    copia = dados.processed / "Ensaio 1" / "ensaio_processado.csv"
    assert copia.read_bytes() == original
    assert (dados.processed / "Ensaio 1" / "ensaio_processado.json").is_file()
    assert solto.read_bytes() == original, "o original fica onde estava"

    data = _process(client, project="Ensaio 1", save=False).get_json()
    assert data["existing_file"] == "data/processed/Ensaio 1/ensaio_processado.csv"


def test_opening_a_project_never_overwrites_its_own_csv(webapp):
    dados, client = webapp
    client.post("/api/projects", json=PROJECT)
    _process(client, project="Ensaio 1")
    _process(client)                                   # um CSV solto diferente
    meu = dados.processed / "Ensaio 1" / "ensaio_processado.csv"
    antes = meu.read_bytes()
    client.get("/api/projects/Ensaio 1")
    assert meu.read_bytes() == antes


def test_processed_list_includes_the_project_folder(webapp):
    dados, client = webapp
    _process(client)
    _process(client, project="Ensaio A")
    _process(client, project="Outro")
    data = client.get("/api/processed?project=Ensaio A").get_json()
    assert data["folder"] == "data/processed/Ensaio A"
    assert "data/processed/Ensaio A/ensaio_processado.csv" in data["files"]
    assert not any("Outro" in f for f in data["files"]), "não mistura projetos"
    assert "data/processed/ensaio_processado.csv" not in data["files"]

    sem_projeto = client.get("/api/processed").get_json()
    assert sem_projeto["files"] == ["data/processed/ensaio_processado.csv"]


# ── sinal bruto na mesma escala do processado ────────────────────────────────

def _medianas(data, canal="S1"):
    bruto = np.array([v for v in data["raw"]["signals"][canal] if v is not None])
    proc = np.array([v for v in data["signals"][canal] if v is not None])
    return np.median(bruto), np.median(proc)


def test_raw_overlay_follows_the_delta_lambda_baseline(webapp):
    _, client = webapp
    data = _process(client, include_raw=True,
                    delta_lambda={"enabled": True, "baseline_samples": "20"}).get_json()
    bruto, proc = _medianas(data)
    assert abs(proc) < 0.01, "Δλ fica perto de zero"
    assert abs(bruto - proc) < 0.01, "o bruto perde a mesma linha de base"


def test_raw_overlay_is_shifted_when_a_step_removes_the_dc_level(webapp):
    _, client = webapp
    data = _process(client, include_raw=True,
                    highpass={"enabled": True, "cutoff": "1", "order": "2"}).get_json()
    bruto, proc = _medianas(data)
    assert abs(bruto - proc) < 0.01
    assert any("deslocado pela mediana" in r for r in data["report"])


def test_raw_overlay_is_untouched_without_level_changes(webapp):
    _, client = webapp
    data = _process(client, include_raw=True).get_json()
    bruto, _ = _medianas(data)
    assert bruto == pytest.approx(1550.0, abs=0.01)


# ── páginas servidas pelo pacote instalado ────────────────────────────────────

def test_index_is_served_from_the_package():
    client = create_app(create=False).test_client()
    assert client.get("/").status_code == 200


def test_page_modules_and_styles_are_served():
    """Cada módulo importado pela página existe e é servido como JavaScript."""
    import re

    client = create_app(create=False).test_client()
    page = client.get("/").get_data(as_text=True)
    assert '<script type="module" src="/static/js/main.js">' in page
    assert client.get("/static/css/app.css").mimetype == "text/css"

    pendentes, vistos = ["main.js"], set()
    while pendentes:
        nome = pendentes.pop()
        if nome in vistos:
            continue
        vistos.add(nome)
        resp = client.get(f"/static/js/{nome}")
        assert resp.status_code == 200, nome
        assert resp.mimetype == "text/javascript", nome
        pendentes += re.findall(r'from "\./([\w-]+\.js)"', resp.get_data(as_text=True))
    feitos = {p.name for p in (WEBAPP / "static" / "js").glob("*.js")}
    assert vistos == feitos, "todo módulo da pasta é alcançado a partir de main.js"


# ── uma instância por create_app ─────────────────────────────────────────────

def test_two_apps_do_not_share_the_data_folder(tmp_path):
    a, b = create_app(tmp_path / "a"), create_app(tmp_path / "b")
    (tmp_path / "a" / "raw" / "so_em_a.ASC").write_text("x", encoding="utf-8")
    arquivos = lambda app: [f["path"] for f in app.test_client().get("/api/files").get_json()["files"]]
    assert arquivos(a) == ["data/raw/so_em_a.ASC"]
    assert arquivos(b) == []


def test_create_app_without_create_makes_no_folders(tmp_path):
    create_app(tmp_path / "dados", create=False)
    assert not (tmp_path / "dados").exists()


def test_file_cache_reloads_a_changed_file(tmp_path):
    from braggflow.webapp.state import FileCache

    leituras = []
    cache = FileCache(lambda p: leituras.append(p) or p.read_text(), size=1)
    arquivo, outro = tmp_path / "a.txt", tmp_path / "b.txt"
    arquivo.write_text("1")
    outro.write_text("x")

    assert cache.get(arquivo) == "1" and cache.get(arquivo) == "1"
    assert len(leituras) == 1, "a segunda leitura vem do cache"
    arquivo.write_text("22")                     # tamanho novo = versão nova
    assert cache.get(arquivo) == "22"
    cache.get(outro)                             # size=1: tira o arquivo a.txt
    cache.get(arquivo)
    assert len(leituras) == 4


def test_file_cache_limit_can_count_points_instead_of_files(tmp_path):
    from braggflow.webapp.state import FileCache

    cache = FileCache(lambda p: p.read_text(), size=10, weigh=len)    # peso = nº de caracteres
    a, b, c = (tmp_path / n for n in ("a.txt", "b.txt", "c.txt"))
    for arquivo in (a, b, c):
        arquivo.write_text("1234")
        cache.get(arquivo)
    assert [k[0] for k in cache._entries] == [str(b), str(c)], "4 + 4 cabem em 10; o mais antigo saiu"
    c.write_text("x" * 50)                       # sozinho passa do limite, mas fica (é o mais recente)
    assert cache.get(c) == "x" * 50 and [k[0] for k in cache._entries] == [str(c)]


# ── espectros LMR: transmissão a partir do bruto e evolução entre arquivos ────

LMR_PREPARO = {"lambda_min": 450, "lambda_max": 950, "smooth_window": 21, "detrend": 2}


def test_spectra_evolution_endpoint(webapp):
    from .lmr_synthetic import lmr_series

    dados, client = webapp
    caminhos = lmr_series(dados.raw, resonances=(870.0, 866.0, 862.0))
    items = [{"file": f"data/raw/{c.name}", "settings": LMR_PREPARO} for c in reversed(caminhos)]
    resp = client.post("/api/spectra/evolution", json={"items": items, "kind": "min"})
    data = resp.get_json()
    assert resp.status_code == 200, data
    assert data["x"] == "time" and data["unit"] == "%" and data["warnings"] == []
    assert [f["file"] for f in data["files"]] == [f"data/raw/{c.name}" for c in caminhos]
    assert data["files"][1]["acquired"] == "2026-03-02T09:31:30.500"
    lams = [p["wavelength"] for p in data["tracks"][0]["points"]]
    assert lams == pytest.approx([870, 866, 862], abs=1.5)

    resp = client.post("/api/spectra/evolution", json={"items": items[:1]})
    assert resp.status_code == 400 and "dois ou mais" in resp.get_json()["error"]


def test_spectra_evolution_warns_about_files_without_date(webapp):
    from datetime import datetime

    from .lmr_synthetic import lmr_series

    dados, client = webapp
    com = lmr_series(dados.raw / "com", resonances=(870.0, 866.0))
    sem = lmr_series(dados.raw / "sem", resonances=(862.0,), header=False,
                     start=datetime(2026, 3, 2, 9, 41, 11))
    items = [{"file": f"data/raw/{c.parent.name}/{c.name}", "settings": LMR_PREPARO} for c in com + sem]
    data = client.post("/api/spectra/evolution", json={"items": items}).get_json()
    assert any("mesmo dia" in a for a in data["warnings"])
    # o arquivo sem cabeçalho (09:41) ganha a data dos outros e fica por último
    assert data["files"][-1]["file"].endswith("09-41-11-000.txt")
    assert data["files"][-1]["acquired"] == "09:41:11.000", "sem cabeçalho: só a hora"
    assert data["files"][-1]["elapsed_s"] == pytest.approx(656.0)


def test_preview_converts_raw_counts_with_source_and_dark(webapp):
    from .lmr_synthetic import (DARK_COUNTS, WAVELENGTH, sample_counts, source_counts,
                                transmission, write_oceanview)

    dados, client = webapp
    dados.raw.mkdir(parents=True, exist_ok=True)
    write_oceanview(dados.raw / "amostra.txt", sample_counts(transmission(780.0)))
    write_oceanview(dados.raw / "fonte.txt", source_counts())
    write_oceanview(dados.raw / "fundo.txt", np.full(WAVELENGTH.size, DARK_COUNTS))

    bruto = client.post("/api/spectra/preview", json={
        "file": "data/raw/amostra.txt", "settings": {**LMR_PREPARO, "find_min": True}}).get_json()
    assert bruto["unit"] == "a.u." and bruto["acquired_from"] == "header"

    data = client.post("/api/spectra/preview", json={
        "file": "data/raw/amostra.txt",
        "settings": {**LMR_PREPARO, "find_min": True, "prominence": 0.5,
                     "reference_file": "data/raw/fonte.txt", "dark_file": "data/raw/fundo.txt"},
    }).get_json()
    assert data["unit"] == "%"
    principal = max(data["traces"][0]["extrema"], key=lambda e: e["prominence"])
    assert principal["wavelength"] == pytest.approx(780.0, abs=1.5)

    resp = client.post("/api/spectra/preview", json={
        "file": "data/raw/amostra.txt", "settings": {"reference_file": "data/../fora.txt"}})
    assert resp.status_code == 400 and "fora de data/" in resp.get_json()["error"]


# ── medição de um trecho do gráfico ───────────────────────────────────────────

def test_series_stats_measures_the_processed_signal_without_reprocessing(webapp, monkeypatch):
    import braggflow.webapp.app as app_module
    from braggflow.analysis import selection_statistics

    dados, client = webapp
    opcoes = {"file": "data/raw/ensaio.ASC", "sensors": SENSORS,
              "cleaning": {"enabled": True}, "nulls": {"enabled": True},
              "savgol": {"enabled": True, "window_length": "11", "polyorder": "2"}}
    processado = client.post("/api/process", json={**opcoes, "save": False}).get_json()

    chamadas = []
    original = app_module.run_recipe
    monkeypatch.setattr(app_module, "run_recipe", lambda *a, **k: chamadas.append(1) or original(*a, **k))
    resp = client.post("/api/series/stats", json={"options": {**opcoes, "save": True, "include_raw": True},
                                                  "start": 2.0, "end": 6.0})
    data = resp.get_json()
    assert resp.status_code == 200, data
    assert chamadas == [], "o resultado mostrado no gráfico é reaproveitado"
    assert [c["channel"] for c in data["channels"]] == processado["channels"]
    assert data["duration"] == pytest.approx(4.0)
    s1 = data["channels"][0]
    assert s1["unit"] == "nm" and s1["n"] > 150, "medido no sinal inteiro, não no decimado"
    assert s1["mean"] == pytest.approx(1550.0, abs=0.01)

    # outra receita: processa uma vez e confere com o cálculo direto
    outra = {**opcoes, "savgol": {"enabled": False}}
    resp = client.post("/api/series/stats", json={"options": outra, "start": 2.0, "end": 6.0,
                                                  "relative": True}).get_json()
    assert chamadas == [1]
    pipeline, _, _ = original([dados.raw / "ensaio.ASC"], outra)
    t, sig, _ = pipeline.get_data()
    esperado = selection_statistics(t, sig[:, 1], 2.0, 6.0, relative=True)
    s2 = resp["channels"][1]
    for chave in ("mean", "std", "delta", "value_start", "slope", "n"):
        assert s2[chave] == pytest.approx(esperado[chave]), chave


def test_series_stats_rejects_bad_ranges(webapp):
    _, client = webapp
    resp = client.post("/api/series/stats", json={"options": {"file": "data/raw/ensaio.ASC"},
                                                  "start": 5, "end": 5})
    assert resp.status_code == 400 and "início e fim" in resp.get_json()["error"]
    resp = client.post("/api/series/stats", json={"options": {}, "start": 1, "end": 5})
    assert resp.status_code == 400


def test_series_intervals_uses_the_markers_on_the_processed_signal(webapp):
    _, client = webapp
    opcoes = {"file": "data/raw/ensaio.ASC", "sensors": SENSORS,
              "cleaning": {"enabled": True}, "nulls": {"enabled": True}}
    corpo = {"options": opcoes, "markers": [{"time": "6", "label": "salto"}],
             "analysis": {"step_window": "1"}}
    data = client.post("/api/series/intervals", json=corpo).get_json()
    assert data["unit"] == "nm" and data["n_markers"] == 1 and data["relative"] is False
    assert [c["key"] for c in data["curves"]] == ["S1", "S2"]
    s2 = data["curves"][1]
    assert [i["label"] for i in s2["intervals"]] == ["antes da 1ª marcação", "salto"]
    assert s2["intervals"][0]["mean"] == pytest.approx(1545.0, abs=0.05)
    assert len(s2["steps"]) == 1

    relativo = client.post("/api/series/intervals", json={**corpo, "relative": True}).get_json()
    assert relativo["curves"][1]["intervals"][0]["mean"] == pytest.approx(
        s2["intervals"][0]["mean"] - 1545.0, abs=0.01)

    resp = client.post("/api/series/intervals", json={"options": {}, "markers": []})
    assert resp.status_code == 400 and "Processe" in resp.get_json()["error"]


def test_process_leaves_hidden_columns_out_of_the_csv(webapp):
    dados, client = webapp
    sensores = [dict(SENSORS[0]), dict(SENSORS[1], hidden=True)]
    data = _process(client, sensors=sensores).get_json()
    assert data["channels"] == ["S1"]
    csv = dados.processed / "ensaio_processado.csv"
    assert csv.read_text(encoding="utf-8").splitlines()[0] == "Time [s],S1 [nm]"
    meta = read_metadata(csv)
    assert [s["hidden"] for s in meta["setup"]["sensors"]] == [False, True]


def _dois_vales(pasta, ressonancias, segundo=600.0):
    """Série LMR com um segundo vale fixo em ``segundo`` nm, mais raso que o principal."""
    from .lmr_synthetic import WAVELENGTH, lmr_series

    return lmr_series(pasta, resonances=ressonancias,
                      extra=2.5 / (1.0 + ((WAVELENGTH - segundo) / 15.0) ** 2))


def test_evolution_tracks_the_valley_near_the_reference_wavelength(webapp):
    dados, client = webapp
    caminhos = _dois_vales(dados.raw, (870.0, 866.0, 862.0))
    items = [{"file": f"data/raw/{c.name}"} for c in caminhos]
    pedido = {"items": items, "settings": LMR_PREPARO, "kind": "min"}

    principal = client.post("/api/spectra/evolution", json={**pedido, "mode": "prominent"}).get_json()
    assert [p["wavelength"] for p in principal["tracks"][0]["points"]] == pytest.approx([870, 866, 862], abs=1)

    data = client.post("/api/spectra/evolution",
                       json={**pedido, "mode": "reference", "reference": "605", "window": "20"}).get_json()
    assert data["mode"] == "reference" and data["reference"] == 605 and data["warnings"] == []
    pontos = data["tracks"][0]["points"]
    assert [p["wavelength"] for p in pontos] == pytest.approx([600, 600, 600], abs=1)
    assert {p["located"] for p in pontos} == {"fit"}, "o ajuste no fundo é o padrão"

    data = client.post("/api/spectra/evolution",
                       json={**pedido, "mode": "reference", "reference": "700", "window": "20"}).get_json()
    assert data["tracks"][0]["points"] == [None, None, None]
    assert any("Nenhum vale na janela em 3" in a for a in data["warnings"])

    resp = client.post("/api/spectra/evolution", json={**pedido, "mode": "reference"})
    assert resp.status_code == 400 and "λ de referência" in resp.get_json()["error"]


def test_evolution_ignores_unreadable_files_and_uses_the_common_settings(webapp):
    from .lmr_synthetic import lmr_series

    dados, client = webapp
    caminhos = lmr_series(dados.raw, resonances=(870.0, 866.0, 862.0))
    items = ([{"file": f"data/raw/{c.name}"} for c in caminhos]
             + [{"file": "data/raw/ensaio.ASC"}, {"file": None}, {"file": f"data/raw/{caminhos[0].name}"}])
    data = client.post("/api/spectra/evolution",
                       json={"items": items, "settings": LMR_PREPARO, "mode": "prominent"}).get_json()
    assert len(data["files"]) == 3, "o repetido entra uma vez só"
    assert [i["file"] for i in data["skipped"]] == ["data/raw/ensaio.ASC", ""]
    assert any("2 arquivo(s) ignorado(s)" in a for a in data["warnings"])
    assert [p["wavelength"] for p in data["tracks"][0]["points"]] == pytest.approx([870, 866, 862], abs=1)

    resp = client.post("/api/spectra/evolution", json={"items": items[2:5], "settings": LMR_PREPARO})
    assert resp.status_code == 400 and "Não deu para ler" in resp.get_json()["error"]


def test_evolution_reuses_the_analysed_spectra(webapp, monkeypatch):
    import braggflow.webapp.app as modulo

    from .lmr_synthetic import lmr_series

    dados, client = webapp
    caminhos = lmr_series(dados.raw, resonances=(870.0, 866.0, 862.0))
    chamadas = []
    original = modulo.analyse_spectrum
    monkeypatch.setattr(modulo, "analyse_spectrum", lambda *a, **k: chamadas.append(1) or original(*a, **k))
    pedido = {"items": [{"file": f"data/raw/{c.name}"} for c in caminhos], "settings": LMR_PREPARO}

    client.post("/api/spectra/evolution", json={**pedido, "mode": "prominent"})
    client.post("/api/spectra/evolution", json={**pedido, "mode": "reference", "reference": 866})
    client.post("/api/spectra/evolution", json={**pedido, "mode": "follow", "locate": "centroid"})
    assert len(chamadas) == 3, "trocar o modo não reanalisa"

    client.post("/api/spectra/evolution", json={**pedido, "settings": {**LMR_PREPARO, "smooth_window": 31}})
    assert len(chamadas) == 6, "outro preparo, outra análise"
    caminhos[0].write_text(caminhos[0].read_text(encoding="utf-8") + "\r\n", encoding="utf-8")
    client.post("/api/spectra/evolution", json={**pedido, "mode": "prominent"})
    assert len(chamadas) == 7, "arquivo alterado é lido de novo"


def test_upload_takes_many_files_and_keeps_the_folder(webapp):
    dados, client = webapp
    resp = client.post("/api/upload", content_type="multipart/form-data", data={"file": [
        (io.BytesIO(b"500\t1\n501\t2\n"), "LMR dia 1/a.txt"),
        (io.BytesIO(b"500\t1\n501\t2\n"), "LMR dia 1/sub/b.txt"),
        (io.BytesIO(b"x"), "LMR dia 1/notas.docx"),
        (io.BytesIO(b"500\t1\n"), "../../fora.txt"),
    ]})
    data = resp.get_json()
    assert resp.status_code == 200, data
    assert data["files"] == ["data/uploads/LMR dia 1/a.txt", "data/uploads/LMR dia 1/sub/b.txt",
                             "data/uploads/fora.txt"]
    assert len(data["errors"]) == 1 and "notas.docx" in data["errors"][0]
    assert (dados.uploads / "LMR dia 1" / "sub" / "b.txt").is_file()

    listados = [f["path"] for f in client.get("/api/files").get_json()["files"]]
    assert {"data/uploads/LMR dia 1/a.txt", "data/uploads/LMR dia 1/sub/b.txt"} <= set(listados)


@pytest.mark.parametrize("nome, salvo", [
    ("###.asc", "data/uploads/upload.asc"),
    ("ensaio (1).ASC", "data/uploads/ensaio 1.ASC"),
    ("dia#1/%%.txt", "data/uploads/dia1/upload.txt"),
])
def test_an_upload_name_with_only_symbols_keeps_its_extension(webapp, nome, salvo):
    """"###.asc" virava "asc", sem extensão, e sumia da lista de arquivos."""
    _, client = webapp
    resposta = client.post("/api/upload", data={"file": (io.BytesIO(b"0\t1550\n1\t1551\n"), nome)})
    assert resposta.get_json()["files"] == [salvo]
    assert salvo in [f["path"] for f in client.get("/api/files").get_json()["files"]]


def test_a_join_of_many_files_is_read_from_disk_once(webapp, monkeypatch):
    """O cache dos arquivos do interrogador é por tamanho: uma junção de 5 não relê tudo a cada mudança."""
    import braggflow.webapp.state as state
    dados, client = webapp
    nomes = []
    for i in range(5):
        (dados.raw / f"parte{i}.ASC").write_bytes((dados.raw / "ensaio.ASC").read_bytes())
        nomes.append(f"data/raw/parte{i}.ASC")
    lidos = []
    original = client.application.extensions["braggflow"].interrogator._loader
    client.application.extensions["braggflow"].interrogator._loader = lambda p: (lidos.append(p.name), original(p))[1]
    for janela in ("1", "2"):
        assert _process(client, file=None, files=nomes, save=False,
                        window={"start": janela, "end": ""}).status_code == 200
    assert sorted(lidos) == sorted(f"parte{i}.ASC" for i in range(5))


def test_upload_with_the_same_name_keeps_the_earlier_file(webapp):
    dados, client = webapp

    def enviar(conteudo):
        return client.post("/api/upload", data={"file": (io.BytesIO(conteudo), "ensaio.txt")}).get_json()["files"]

    assert enviar(b"500\t1\n") == ["data/uploads/ensaio.txt"]
    assert enviar(b"500\t1\n") == ["data/uploads/ensaio.txt"], "o mesmo arquivo de novo: reaproveita"
    assert enviar(b"600\t2\n") == ["data/uploads/ensaio (2).txt"], "outro conteúdo: não apaga o primeiro"
    assert (dados.uploads / "ensaio.txt").read_bytes() == b"500\t1\n"


def test_an_upload_named_like_a_file_in_raw_gets_its_own_name(webapp):
    """data/raw/ensaio.ASC e data/uploads/ensaio.ASC gravariam o mesmo ensaio_processado.csv."""
    dados, client = webapp
    resposta = client.post("/api/upload", data={"file": (io.BytesIO(b"0\t1550\n1\t1551\n"), "ensaio.ASC")})
    assert resposta.get_json()["files"] == ["data/uploads/ensaio (2).ASC"]
    pasta = client.post("/api/upload", data={"file": (io.BytesIO(b"0\t1550\n"), "dia1/ensaio.ASC")})
    assert pasta.get_json()["files"] == ["data/uploads/dia1/ensaio.ASC"], "numa pasta, o CSV leva a pasta"


def test_files_with_the_same_name_in_different_folders_get_their_own_csv(webapp):
    dados, client = webapp
    for pasta in ("dia1", "dia2"):
        (dados.raw / pasta).mkdir()
        (dados.raw / pasta / "ensaio.ASC").write_bytes((dados.raw / "ensaio.ASC").read_bytes())
    salvos = {_process(client, file=f"data/raw/{pasta}/ensaio.ASC", project="P").get_json()["processed_file"]
              for pasta in ("dia1", "dia2")}
    assert salvos == {"data/processed/P/raw__dia1__ensaio_processado.csv",
                      "data/processed/P/raw__dia2__ensaio_processado.csv"}
    raiz = _process(client, project="P").get_json()["processed_file"]
    assert raiz == "data/processed/P/ensaio_processado.csv", "na raiz, o nome de sempre"

    # A mesma pasta enviada pela página (data/uploads) não cruza com a de data/raw
    (dados.uploads / "dia1").mkdir(parents=True)
    (dados.uploads / "dia1" / "ensaio.ASC").write_bytes((dados.raw / "ensaio.ASC").read_bytes())
    enviado = _process(client, file="data/uploads/dia1/ensaio.ASC", project="P").get_json()["processed_file"]
    assert enviado == "data/processed/P/dia1__ensaio_processado.csv"


def test_evolution_figure(webapp):
    from .lmr_synthetic import lmr_series

    dados, client = webapp
    caminhos = lmr_series(dados.raw, resonances=(870.0, 866.0, 862.0))
    evolucao = {"items": [{"file": f"data/raw/{c.name}"} for c in caminhos],
                "settings": LMR_PREPARO, "mode": "prominent", "y": "delta",
                "events": [{"at": "2026-03-02T09:31:00", "label": "água", "color": "#2E8B57"}]}
    pedido = {"source": "evolution", "evolution": evolucao, "style": {"data": {"time_unit": "min"}}}
    resp = client.post("/api/figure", json=pedido)
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["image"]

    resp = client.post("/api/figure/download", json={**pedido, "style": {"export": {"format": "svg"}}})
    assert resp.status_code == 200
    assert "filename=evolucao_figura.svg" in resp.headers["Content-Disposition"]

    resp = client.post("/api/figure", json={**pedido, "tracks": ["outra"]})
    assert resp.status_code == 400 and "trilha" in resp.get_json()["error"]
    assert client.post("/api/analysis", json=pedido).status_code == 400

    por_ordem = {**pedido, "evolution": {**evolucao, "x": "order"}}     # o evento fica entre o 1º e o 2º
    assert client.post("/api/figure", json=por_ordem).status_code == 200


def test_catman_binary_spectra_are_uploaded_listed_and_analysed(webapp):
    from .catman_synthetic import catman_bytes, fbg_spectrum

    _, client = webapp
    lam, refl = fbg_spectrum(peaks=(1535.0, 1555.0))
    resp = client.post("/api/upload", content_type="multipart/form-data", data={"file": [
        (io.BytesIO(catman_bytes([("Spectrum CH1", "db", refl), ("Wavelength CH1", "nm", lam)])), "FBG.BIN"),
    ]})
    assert resp.status_code == 200 and resp.get_json()["files"] == ["data/uploads/FBG.BIN"]
    kinds = {f["path"]: f["kind"] for f in client.get("/api/files").get_json()["files"]}
    assert kinds["data/uploads/FBG.BIN"] == "spectrum"

    trace = client.post("/api/spectra/preview", json={
        "file": "data/uploads/FBG.BIN", "settings": {"find_max": True, "max_peaks": 2},
    }).get_json()["traces"][0]
    assert trace["name"] == "Spectrum CH1" and trace["n_points"] == 4000
    assert [round(e["wavelength"]) for e in trace["extrema"]] == [1535, 1555]


def test_evolution_events_come_back_in_seconds_from_the_first_spectrum(webapp):
    from .lmr_synthetic import lmr_series

    dados, client = webapp
    caminhos = lmr_series(dados.raw, resonances=(870.0, 866.0, 862.0))     # 09:30:15, + 75,5 s cada
    pedido = {"items": [{"file": f"data/raw/{c.name}"} for c in caminhos], "settings": LMR_PREPARO,
              "events": [{"at": "2026-03-02T09:32:00", "label": "glicerina", "color": "#8B008B"},
                         {"at": "2026-03-02T09:31:00.500", "label": "água"}]}
    data = client.post("/api/spectra/evolution", json=pedido).get_json()
    assert data["start"] == "2026-03-02T09:30:15.000"
    assert [(e["label"], e["elapsed_s"]) for e in data["events"]] == [("água", 45.5), ("glicerina", 105.0)]
    assert data["events"][0]["color"] == "#4682B4", "sem cor: a padrão"

    # sem o 1º espectro, o evento continua no mesmo instante: só o tempo decorrido muda
    sem_o_primeiro = {**pedido, "items": pedido["items"][1:]}
    data = client.post("/api/spectra/evolution", json=sem_o_primeiro).get_json()
    assert data["events"][0]["elapsed_s"] == pytest.approx(45.5 - 75.5)

    resp = client.post("/api/spectra/evolution", json={**pedido, "events": [{"at": "ontem"}]})
    assert resp.status_code == 400 and "Instante inválido" in resp.get_json()["error"]


def test_evolution_figure_legend_follows_the_figure_language(webapp, monkeypatch):
    import braggflow.webapp.app as modulo

    from .lmr_synthetic import lmr_series

    dados, client = webapp
    caminhos = lmr_series(dados.raw, resonances=(870.0, 866.0, 862.0))
    legendas = []
    original = modulo.render_curve_figure
    monkeypatch.setattr(modulo, "render_curve_figure",
                        lambda items, *a, **k: legendas.append([i["label"] for i in items]) or original(items, *a, **k))
    evolucao = {"items": [{"file": f"data/raw/{c.name}"} for c in caminhos], "settings": LMR_PREPARO,
                "mode": "reference", "reference": "870.4", "window": "20"}
    for idioma in ("en", "pt"):
        resp = client.post("/api/figure", json={"source": "evolution", "evolution": evolucao,
                                                "style": {"axes": {"language": idioma}}})
        assert resp.status_code == 200, resp.get_json()
    assert legendas == [["valley near 870.4 nm"], ["vale perto de 870,4 nm"]]


# ── evolução: técnicas de posição, cache e caminhos ──────────────────────────

@pytest.mark.parametrize("tecnica", ["gaussian", "lorentzian", "midpoint"])
def test_evolution_position_can_be_a_shape_fit_or_the_width_midpoint(webapp, tecnica):
    from .lmr_synthetic import lmr_series

    dados, client = webapp
    caminhos = lmr_series(dados.raw, resonances=(870.0, 866.0, 862.0))
    pedido = {"items": [{"file": f"data/raw/{c.name}"} for c in caminhos], "settings": LMR_PREPARO,
              "mode": "prominent"}
    data = client.post("/api/spectra/evolution", json={**pedido, "locate": tecnica}).get_json()
    pontos = data["tracks"][0]["points"]
    assert data["locate"] == tecnica and data["warnings"] == []
    assert {p["located"] for p in pontos} == {tecnica}
    assert [p["wavelength"] for p in pontos] == pytest.approx([870, 866, 862], abs=2)
    assert all(p["wavelength"] != p["vertex"] for p in pontos)

    resp = client.post("/api/spectra/evolution", json={**pedido, "locate": "wavelet"})
    assert resp.status_code == 400 and "Posição do extremo" in resp.get_json()["error"]


def test_evolution_says_when_the_chosen_position_was_not_possible(webapp):
    """Vales em dB com menos de 3 dB: sem largura, o ajuste gaussiano dá lugar ao vértice."""
    dados, client = webapp
    wl = np.linspace(1540.0, 1560.0, 801)
    for i in range(2):
        y = -2.0 * np.exp(-0.5 * ((wl - 1550.0 - 0.1 * i) / 0.5) ** 2)
        linhas = [f"{a:.4f}\t{b:.6f}" for a, b in zip(wl, y)]
        (dados.raw / f"raso_{i}.txt").write_text("\n".join(linhas) + "\n", encoding="utf-8")
    data = client.post("/api/spectra/evolution", json={
        "items": [{"file": f"data/raw/raso_{i}.txt"} for i in range(2)], "mode": "prominent",
        "settings": {"intensity_scale": "db"}, "locate": "gaussian"}).get_json()
    assert {p["located"] for p in data["tracks"][0]["points"]} == {"vertex"}
    assert any("Sem o ajuste gaussiano em 2 ponto(s)" in aviso for aviso in data["warnings"])


def test_changing_the_preparation_does_not_read_the_files_again(webapp):
    from .lmr_synthetic import lmr_series

    dados, client = webapp
    caminhos = lmr_series(dados.raw, resonances=(870.0, 866.0, 862.0))
    cache = client.application.extensions["braggflow"].spectra
    leituras, original = [], cache._loader
    cache._loader = lambda path: leituras.append(path.name) or original(path)
    pedido = {"items": [{"file": f"data/raw/{c.name}"} for c in caminhos], "mode": "prominent"}

    client.post("/api/spectra/evolution", json={**pedido, "settings": LMR_PREPARO})
    client.post("/api/spectra/evolution", json={**pedido, "settings": {**LMR_PREPARO, "smooth_window": 31}})
    client.post("/api/spectra/evolution", json={**pedido, "kind": "max", "settings": LMR_PREPARO})
    assert sorted(leituras) == sorted(c.name for c in caminhos), "cada arquivo é lido uma vez só"


def test_spectra_of_the_same_instrument_share_one_wavelength_axis(webapp):
    from braggflow.webapp.state import _spectrum_bytes

    from .lmr_synthetic import WAVELENGTH, lmr_series, transmission, write_oceanview

    dados, client = webapp
    caminhos = lmr_series(dados.raw, resonances=(870.0, 866.0))
    outro = write_oceanview(dados.raw / "curto.txt", transmission(800.0))
    outro.write_bytes(b"\r\n".join(outro.read_bytes().split(b"\r\n")[:-200]) + b"\r\n")   # 199 pontos a menos: outro eixo
    cache = client.application.extensions["braggflow"].spectra
    a, b, c = (cache.get(caminho).spectra[0] for caminho in (*caminhos, outro))
    assert a.wavelength is b.wavelength and a.intensity is not b.intensity
    assert c.wavelength is not a.wavelength and len(c.wavelength) == WAVELENGTH.size - 199
    with pytest.raises(ValueError):
        a.wavelength[0] = 0.0                                 # dividido: ninguém pode alterar
    assert _spectrum_bytes(cache.get(caminhos[0])) == 16 * WAVELENGTH.size


def test_data_paths_are_resolved_once_per_folder_and_never_leave_the_data_folder(webapp, tmp_path):
    dados, _ = webapp
    (dados.raw / "sub").mkdir()
    (dados.raw / "sub" / "b.txt").write_text("1\t2\n")
    segredo = tmp_path / "fora.txt"
    segredo.write_text("segredo")
    pastas = {}
    assert dados.resolve("data/raw/ensaio.ASC", pastas) == dados.resolve("data/raw/ensaio.ASC")
    assert dados.resolve("data/raw/sub/b.txt", pastas) == dados.resolve("data/raw/sub/b.txt")
    assert set(pastas) == {("raw",), ("raw", "sub")}
    assert dados.rel(dados.resolve("data/raw/sub/b.txt", pastas)) == "data/raw/sub/b.txt"
    for ruim in ("data/raw/../../fora.txt", "data/../fora.txt", "data/raw/nao_existe.txt", "data/raw/sub",
                 "raw/ensaio.ASC", str(segredo)):
        with pytest.raises(ValueError):
            dados.resolve(ruim, pastas)
    try:
        (dados.raw / "atalho.txt").symlink_to(segredo)
        (dados.raw / "pasta_atalho").symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        return                                                # sem permissão para criar atalhos (Windows)
    for ruim in ("data/raw/atalho.txt", "data/raw/pasta_atalho/fora.txt"):
        with pytest.raises(ValueError):
            dados.resolve(ruim, {})


def test_time_unit_reaches_the_processing_and_the_join_preview(webapp):
    _, client = webapp
    segundos = client.post("/api/process", json=_process_options(save=False)).get_json()
    horas = client.post("/api/process", json=_process_options(save=False, time_unit="h")).get_json()
    assert "Tempo do arquivo lido em horas." in horas["report"]
    assert horas["time"][-1] == pytest.approx(segundos["time"][-1] * 3600)

    arquivos = ["data/raw/ensaio.ASC", "data/raw/ensaio.ASC"]
    normal = client.post("/api/concat/preview", json={"files": arquivos}).get_json()
    em_min = client.post("/api/concat/preview", json={"files": arquivos, "time_unit": "min"}).get_json()
    assert em_min["parts"][0]["duration"] == pytest.approx(normal["parts"][0]["duration"] * 60)


# ── tipos dos arquivos guardados entre partidas do servidor ──────────────────

def _lidos_pela_classificacao(monkeypatch):
    import braggflow.webapp.state as state
    lidos = []
    original = state._classify
    monkeypatch.setattr(state, "_classify", lambda p: (lidos.append(p.name), original(p))[1])
    return lidos


def test_file_kinds_are_kept_on_disk_between_server_starts(webapp, monkeypatch):
    """Classificar lê cada arquivo: na partida seguinte, só os novos ou mudados são lidos."""
    dados, client = webapp
    (dados.raw / "outro.ASC").write_bytes((dados.raw / "ensaio.ASC").read_bytes())
    lidos = _lidos_pela_classificacao(monkeypatch)
    primeira = client.get("/api/files").get_json()["files"]
    assert sorted(lidos) == ["ensaio.ASC", "outro.ASC"]
    assert (dados.root / ".braggflow" / "tipos.json").is_file()

    lidos.clear()
    nova = create_app(dados.root, create=False).test_client()        # o servidor reiniciado
    assert nova.get("/api/files").get_json()["files"] == primeira
    assert lidos == [], "nada a classificar de novo"

    (dados.raw / "outro.ASC").write_text("Time\tCH1\n0\t1550\n1\t1551\n2\t1552\n", encoding="utf-8")
    (dados.raw / "ensaio.ASC").unlink()
    nova = create_app(dados.root, create=False).test_client()
    caminhos = [f["path"] for f in nova.get("/api/files").get_json()["files"]]
    assert caminhos == ["data/raw/outro.ASC"] and lidos == ["outro.ASC"], "só o arquivo mudado"
    guardados = json.loads((dados.root / ".braggflow" / "tipos.json").read_text(encoding="utf-8"))
    assert list(guardados) == ["data/raw/outro.ASC"], "o apagado sai do arquivo de tipos"


def test_a_damaged_kinds_file_only_means_classifying_again(webapp, monkeypatch):
    dados, client = webapp
    (dados.root / ".braggflow").mkdir()
    (dados.root / ".braggflow" / "tipos.json").write_text("{não é json", encoding="utf-8")
    lidos = _lidos_pela_classificacao(monkeypatch)
    assert client.get("/api/files").get_json()["files"][0]["kind"] == "timeseries"
    assert lidos == ["ensaio.ASC"]


# ── renomear um arquivo bruto ────────────────────────────────────────────────

def _projeto_com_o_ensaio(client, nome="P"):
    resp = client.post("/api/projects", json={
        "name": nome, "file": "data/raw/ensaio.ASC",
        "series": [{"file": "data/raw/ensaio.ASC", "sensors": [], "processing": {}}],
        "viz_sources": {"series": [f"data/processed/{nome}/ensaio_processado.csv"], "spectra": []},
    })
    assert resp.status_code == 200, resp.get_json()


def test_renaming_a_file_takes_the_projects_and_processed_csvs_along(webapp):
    dados, client = webapp
    _projeto_com_o_ensaio(client, "P")
    _projeto_com_o_ensaio(client, "Q")
    assert _process(client, project="P").status_code == 200

    resp = client.post("/api/files/rename", json={"file": "data/raw/ensaio.ASC", "name": "água 30C"})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json() == {"file": "data/raw/água 30C.ASC", "projects": 2, "csvs": 1}
    assert (dados.raw / "água 30C.ASC").is_file() and not (dados.raw / "ensaio.ASC").exists()
    assert (dados.processed / "P" / "água 30C_processado.csv").is_file()
    assert (dados.processed / "P" / "água 30C_processado.json").is_file()

    for nome in ("P", "Q"):
        projeto = client.get(f"/api/projects/{nome}").get_json()
        assert projeto["file"] == "data/raw/água 30C.ASC"
        assert projeto["series"][0]["file"] == "data/raw/água 30C.ASC"
    assert client.get("/api/projects/P").get_json()["viz_sources"]["series"] == [
        "data/processed/P/água 30C_processado.csv"]
    caminhos = [f["path"] for f in client.get("/api/files").get_json()["files"]]
    assert caminhos == ["data/raw/água 30C.ASC"]


@pytest.mark.parametrize("nome, erro", [
    ("", "Digite o nome novo"),
    ("###", "Digite o nome novo"),
    ("outro", "Já existe um arquivo outro.ASC"),
])
def test_a_rename_that_would_lose_or_overwrite_something_is_refused(webapp, nome, erro):
    dados, client = webapp
    (dados.raw / "outro.ASC").write_bytes(b"0\t1550\n1\t1551\n")
    resp = client.post("/api/files/rename", json={"file": "data/raw/ensaio.ASC", "name": nome})
    assert resp.status_code == 400 and erro in resp.get_json()["error"]
    assert (dados.raw / "ensaio.ASC").is_file()


def test_rename_keeps_the_extension_and_refuses_a_name_taken_in_the_other_folder(webapp):
    dados, client = webapp
    dados.uploads.mkdir(parents=True, exist_ok=True)
    (dados.uploads / "lido.ASC").write_bytes(b"0\t1550\n1\t1551\n")
    resp = client.post("/api/files/rename", json={"file": "data/raw/ensaio.ASC", "name": "lido.ASC"})
    assert resp.status_code == 400 and "outra pasta de dados" in resp.get_json()["error"]
    resp = client.post("/api/files/rename", json={"file": "data/raw/ensaio.ASC", "name": "medida.asc"})
    assert resp.get_json()["file"] == "data/raw/medida.ASC", "a extensão do original fica"


def test_only_raw_and_upload_files_can_be_renamed(webapp):
    dados, client = webapp
    _projeto_com_o_ensaio(client)
    resp = client.post("/api/files/rename", json={"file": "data/projects/P.json", "name": "x"})
    assert resp.status_code == 400 and "data/raw e data/uploads" in resp.get_json()["error"]


# ── statistics of a stretch of the evolution ─────────────────────────────────

def _evolucao_conhecida(monkeypatch, x="time"):
    """
    An evolution with known points, one file per minute: the route is checked
    against values worked out by hand, not against its own output.
    """
    import braggflow.webapp.app as modulo

    def ponto(lam, delta):
        return {"wavelength": lam, "delta": delta, "intensity": 50.0 + delta}

    resultado = {
        "x": x, "unit": "%",
        "files": [{"elapsed_s": 60.0 * i, "index": i + 1} for i in range(5)],
        "tracks": [
            {"key": "vale 1", "name": "valley 1",
             "points": [ponto(860.0, 0.0), ponto(861.0, 1.0), ponto(863.0, 3.0), ponto(865.0, 5.0), ponto(870.0, 10.0)]},
            {"key": "vale 2", "name": "valley 2",
             "points": [ponto(500.0, 0.0), ponto(501.0, 1.0), None, ponto(503.0, 3.0), ponto(504.0, 4.0)]},
        ],
    }
    monkeypatch.setattr(modulo, "_compute_evolution", lambda opcoes: resultado)


def test_evolution_stretch_statistics_match_a_hand_calculation(webapp, monkeypatch):
    _, client = webapp
    _evolucao_conhecida(monkeypatch)
    resp = client.post("/api/spectra/evolution/stats", json={"y": "wavelength", "x": "time", "start": 1, "end": 3})
    assert resp.status_code == 200, resp.get_json()
    dados = resp.get_json()
    assert dados["unit"] == "nm" and dados["x"] == "time"
    um, dois = dados["tracks"]
    # minutes 1, 2 and 3 (the end is included): 861, 863, 865 nm
    assert um["n"] == 3
    np.testing.assert_allclose([um["mean"], um["std"], um["min"], um["max"]], [863.0, 2.0, 861.0, 865.0],
                               rtol=0, atol=1e-9)
    np.testing.assert_allclose([um["delta"], um["slope"]], [4.0, 2.0], rtol=0, atol=1e-9)   # nm, nm/min
    # the missing point at minute 2 is left out, not taken as zero
    assert dois["n"] == 2
    np.testing.assert_allclose([dois["mean"], dois["std"]], [502.0, np.sqrt(2.0)], rtol=0, atol=1e-9)


def test_evolution_stretch_statistics_follow_the_y_quantity_and_the_axis(webapp, monkeypatch):
    _, client = webapp
    _evolucao_conhecida(monkeypatch, x="order")
    resp = client.post("/api/spectra/evolution/stats", json={"y": "intensity", "x": "order", "start": 2, "end": 4})
    dados = resp.get_json()
    assert dados["x"] == "order" and dados["unit"] == "%"
    # spectra 2, 3 and 4: intensity 50 + Δλ = 51, 53, 55
    np.testing.assert_allclose(dados["tracks"][0]["mean"], 53.0, rtol=0, atol=1e-9)
    np.testing.assert_allclose(dados["tracks"][0]["slope"], 2.0, rtol=0, atol=1e-9)   # per spectrum


def test_an_empty_evolution_stretch_is_refused(webapp, monkeypatch):
    _, client = webapp
    _evolucao_conhecida(monkeypatch)
    resp = client.post("/api/spectra/evolution/stats", json={"y": "wavelength", "start": 2, "end": 2})
    assert resp.status_code == 400 and "trecho" in resp.get_json()["error"]


def _calibration_row(x, mean, unit="nm"):
    return {"x": x, "source": "spectra", "unit": unit, "start": 0, "end": 1,
            "curves": [{"key": "vale", "name": "vale", "mean": mean, "std": 0.02, "n": 10}]}


def test_calibration_fit_route(webapp):
    _, client = webapp
    # Hand-calculated line (see tests/test_calibration.py): x = 0..3 and
    # y = 1, 3, 2, 5 give slope 1.1 and R² = 1 − 2.7/8.75; with the first row
    # as baseline, y = 0, 2, 1, 4 and only the intercept moves (1.1 − 1 = 0.1)
    linhas = [_calibration_row(0, 1.0), _calibration_row(1, 3.0), _calibration_row(2, 2.0),
              _calibration_row(None, 9.0), _calibration_row(3, 5.0)]
    resp = client.post("/api/calibration/fit", json={"points": linhas, "degree": 1, "baseline": 0})
    assert resp.status_code == 200
    data = resp.get_json()
    assert [r["used"] for r in data["rows"]] == [True, True, True, False, True]
    assert data["rows"][3]["reason"] == "no_x"
    assert [r["y"] for r in data["rows"][:3]] == [0.0, 2.0, 1.0]
    assert data["rows"][1]["y_raw"] == 3.0 and data["rows"][1]["std"] == 0.02
    assert data["curve"] == "vale" and data["unit"] == "nm" and data["baseline_value"] == 1.0
    np.testing.assert_allclose([c["value"] for c in data["fit"]["coefficients"]], [0.1, 1.1], rtol=1e-12)
    np.testing.assert_allclose(data["fit"]["r2"], 1 - 2.7 / 8.75, rtol=1e-12)
    np.testing.assert_allclose(data["rows"][1]["residual"], 0.8, rtol=1e-12)
    assert len(data["fit_curve"]["x"]) == len(data["fit_curve"]["y"]) > 2


def test_calibration_problems_still_show_the_rows(webapp):
    _, client = webapp
    resp = client.post("/api/calibration/fit", headers={"Accept-Language": "en"},
                       json={"points": [_calibration_row(1, 2.0)], "degree": 1})
    data = resp.get_json()
    assert resp.status_code == 200
    assert data["fit"] is None and "needs at least 2" in data["message"]
    assert data["rows"][0]["used"] is True

    misturadas = [_calibration_row(1, 2.0), _calibration_row(2, 3.0, unit="pm")]
    data = client.post("/api/calibration/fit", headers={"Accept-Language": "en"},
                       json={"points": misturadas}).get_json()
    assert data["fit"] is None and "different units" in data["message"] and len(data["rows"]) == 2


def test_calibration_rejects_an_invalid_degree(webapp):
    _, client = webapp
    resp = client.post("/api/calibration/fit", json={"points": [], "degree": 5})
    assert resp.status_code == 400 and "error" in resp.get_json()

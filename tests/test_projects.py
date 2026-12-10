import json
from pathlib import Path

import pytest

from braggflow.projects import Project
from braggflow.sensors import Sensor


def _project(**overrides):
    data = {
        "name": "Ensaio CO2",
        "file": "data/raw/ensaio.ASC",
        "description": "teste de ciclos",
        "sensors": [Sensor("CH_1 Sensor_1 [nm]", "EFBG1", 1550.1, (1548.0, 1552.0))],
        "processing": {
            "cleaning": {"enabled": True, "jump_threshold": "0.1"},
            "nulls": {"enabled": True, "strategy": "linear"},
            "include_raw": False,
        },
        "markers": [{"time": "300", "label": "CO2", "color": "#C05621"},
                    {"time": "30", "label": "N2", "color": "#4682B4"}],
        "channels": ["EFBG1"],
        "style": {"figure": {"width": 8.89, "layout": "combined"}},
    }
    data.update(overrides)
    return Project(**data)


def test_project_normalizes_its_contents():
    project = _project()
    assert [m["time"] for m in project.markers] == [30.0, 300.0], "marcações ordenadas"
    assert project.style["figure"]["width"] == pytest.approx(8.89)
    assert project.style["export"]["format"] == "pdf", "estilo completado com os padrões"
    assert project.created and project.updated


def test_the_time_unit_of_the_file_is_kept_and_an_unknown_one_dropped():
    assert _project(processing={"time_unit": "min"}).processing == {"time_unit": "min"}
    assert _project(processing={"time_unit": "dias"}).processing == {}


def test_unknown_processing_sections_are_dropped():
    project = _project(processing={"nulls": {"strategy": "linear"}, "hack": {"x": 1},
                                   "outliers": {"method": "rolling", "callback": {"a": 1}}})
    assert set(project.processing) == {"nulls", "outliers"}
    assert project.processing["outliers"] == {"method": "rolling"}


def test_name_is_required():
    with pytest.raises(ValueError, match="nome"):
        _project(name="   ")


@pytest.mark.parametrize("field, value, message", [
    ("markers", [{"time": "x"}], "Tempo inválido"),
    ("style", {"figure": {"width": "-3"}}, "Largura da figura"),
    ("processing", "nada", "Opções de processamento"),
])
def test_invalid_content_is_rejected(field, value, message):
    with pytest.raises(ValueError, match=message):
        _project(**{field: value})


def test_save_and_load_roundtrip(tmp_path):
    path = tmp_path / "projects" / "ensaio.json"
    _project().save(path)
    loaded = Project.load(path)

    original = _project().to_dict()
    for key in ("file", "description", "sensors", "processing", "markers", "channels", "style"):
        assert loaded.to_dict()[key] == original[key]
    assert loaded.created == json.loads(path.read_text(encoding="utf-8"))["created"]


def test_summary_is_short():
    projeto = _project()
    assert projeto.summary() == {
        "name": "Ensaio CO2", "file": "data/raw/ensaio.ASC",
        "description": "teste de ciclos", "updated": projeto.updated,
        "n_sensors": 1, "n_markers": 2, "n_series": 1, "n_spectra": 0,
        "created": projeto.created,
    }


def test_saving_is_atomic(tmp_path, monkeypatch):
    destino = tmp_path / "Ensaio CO2.json"
    _project().save(destino)
    antes = destino.read_text(encoding="utf-8")

    def falha(self, alvo):
        raise PermissionError("arquivo travado pelo OneDrive")
    monkeypatch.setattr(Path, "replace", falha)
    with pytest.raises(PermissionError):
        _project(description="mudou").save(destino)
    assert destino.read_text(encoding="utf-8") == antes, "a versão anterior fica inteira"
    assert [p.name for p in tmp_path.iterdir()] == ["Ensaio CO2.json"], "sem temporário largado"


# ── um estado por arquivo ─────────────────────────────────────────────────────

def test_series_entries_keep_their_own_options():
    project = _project(series=[
        {"file": "data/raw/a.ASC", "include": True,
         "sensors": [{"channel": "CH_1", "name": "A", "band": [1548, 1552]}],
         "processing": {"savgol": {"enabled": True, "window_length": "11"}}},
        {"file": "data/raw/b.ASC", "include": False,
         "processing": {"savgol": {"enabled": False}}},
    ])
    first, second = project.series
    assert first["sensors"][0]["band"] == [1548.0, 1552.0]
    assert first["processing"]["savgol"]["window_length"] == "11"
    assert second["include"] is False and second["sensors"] == []
    assert second["processing"]["savgol"] == {"enabled": False}


def test_old_project_with_a_single_file_still_opens():
    """Projetos salvos antes das abas separadas viram uma entrada de série."""
    project = Project.from_dict({
        "name": "Antigo", "file": "data/raw/ensaio.ASC", "source": "timeseries",
        "sensors": [{"channel": "CH_1", "name": "EFBG1"}],
        "processing": {"nulls": {"strategy": "linear"}},
    })
    assert project.source == "series"
    assert [e["file"] for e in project.series] == ["data/raw/ensaio.ASC"]
    assert project.series[0]["sensors"][0]["name"] == "EFBG1"


def test_spectrum_settings_are_validated_per_file():
    project = _project(spectra_files=[
        {"file": "data/raw/AR.dat", "settings": {"smooth_window": "41", "normalize": "minmax"}},
        {"file": "data/raw/H2O.dat"},
    ])
    assert project.spectra_files[0]["settings"]["smooth_window"] == 41
    assert project.spectra_files[1]["settings"] is None, "sem preparo próprio: usa o comum"

    with pytest.raises(ValueError, match=r"\[AR.dat\] Normalização"):
        _project(spectra_files=[{"file": "data/raw/AR.dat", "settings": {"normalize": "x"}}])


def test_common_spectrum_settings_exclusions_and_evolution_are_kept():
    project = _project(
        spectra_files=[{"file": "data/raw/a.txt", "exclude": True}, {"file": "data/raw/b.txt"}],
        spectra_common=True, spectra_settings={"smooth_window": "21", "detrend": "2"},
        evolution={"mode": "reference", "reference": "870,5", "window": "15"},
        source="evolution",
    )
    dados = Project.from_dict(project.to_dict())
    assert dados.spectra_common is True
    assert dados.spectra_settings["smooth_window"] == 21 and dados.spectra_settings["detrend"] == 2
    assert [e["exclude"] for e in dados.spectra_files] == [True, False]
    assert dados.evolution["reference"] == 870.5 and dados.evolution["window"] == 15
    assert dados.evolution["locate"] == "fit" and dados.source == "evolution"

    com_eventos = Project.from_dict(_project(evolution_events=[
        {"at": "1900-01-01T09:41:00", "label": "Glicerina", "color": "#8B008B"},
        {"at": "1900-01-01T09:35:30.25", "label": "Água"}]).to_dict())
    assert [(e["at"], e["label"]) for e in com_eventos.evolution_events] == [
        ("1900-01-01T09:35:30.250", "Água"), ("1900-01-01T09:41:00.000", "Glicerina")]
    # Frações de segundo com qualquer número de casas e o sufixo Z (o Python 3.10 recusa os dois)
    outras = Project.from_dict(_project(evolution_events=[
        {"at": "2026-03-02T09:30:15.5Z"}, {"at": "2026-03-02T09:30:16.1234567"}]).to_dict())
    assert [e["at"] for e in outras.evolution_events] == [
        "2026-03-02T09:30:15.500", "2026-03-02T09:30:16.123"]
    with pytest.raises(ValueError, match=r"\[evento 1\] Cor"):
        _project(evolution_events=[{"at": "1900-01-01T09:41:00", "color": "nada"}])

    antigo = _project(spectra_files=[{"file": "data/raw/a.txt", "settings": {}}])
    assert antigo.spectra_common is None, "projeto de antes da opção: a página decide ao abrir"

    with pytest.raises(ValueError, match="Modo"):
        _project(evolution={"mode": "x"})


def test_viz_sources_are_kept():
    project = _project(viz_sources={"series": ["data/processed/a.csv"], "spectra": ["data/raw/AR.dat"]})
    assert project.to_dict()["viz_sources"] == {
        "series": ["data/processed/a.csv"], "spectra": ["data/raw/AR.dat"]}


def test_saving_an_opened_project_again_keeps_working():
    """Reproduz o erro: salvar um projeto que já tinha sido aberto."""
    original = _project(series=[{
        "file": "data/raw/a.ASC",
        "sensors": [{"channel": "CH_1", "name": "EFBG1", "band": [1548, 1552]},
                    {"channel": "CH_2", "name": "EFBG2", "band": None}],
        "processing": {"nulls": {"strategy": "linear"}},
    }])
    reaberto = Project.from_dict(original.to_dict())
    de_novo = Project.from_dict(reaberto.to_dict())

    sensores = de_novo.series[0]["sensors"]
    assert sensores[0]["band"] == [1548.0, 1552.0]
    assert sensores[1]["band"] is None


def test_sensor_without_band_values_does_not_break_the_project():
    project = _project(series=[{
        "file": "data/raw/a.ASC",
        "sensors": [{"channel": "CH_1", "name": "EFBG1", "band": [None, None],
                     "nominal_wavelength": None}],
    }])
    assert project.series[0]["sensors"][0]["band"] is None


def test_calibration_tab_is_kept_with_the_project(tmp_path):
    linha = {"x": "1,333", "source": "spectra", "label": "vale · 10–18 min", "unit": "nm",
             "start": 10, "end": 18, "axis": "min", "quantity": "wavelength",
             "curves": [{"key": "vale", "name": "Vale", "mean": 1550.21, "std": 0.02, "n": 24}]}
    path = tmp_path / "ensaio.json"
    _project(calibration={"points": [linha], "baseline": 0, "degree": "2", "x_unit": "RIU"}).save(path)
    loaded = Project.load(path).calibration
    assert loaded["degree"] == 2 and loaded["baseline"] == 0 and loaded["x_unit"] == "RIU"
    assert loaded["points"][0]["x"] == 1.333
    assert loaded["points"][0]["curves"] == [{"key": "vale", "name": "Vale", "mean": 1550.21,
                                              "std": 0.02, "n": 24}]


def test_project_without_calibration_gets_the_defaults():
    assert _project().calibration["degree"] == 1


def test_invalid_calibration_degree_is_rejected():
    with pytest.raises(ValueError, match="Grau do polinômio"):
        _project(calibration={"degree": 9})

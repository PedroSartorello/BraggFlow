import pytest
import numpy as np
from braggflow.io.reader import (
	classify_file,
	describe_file,
	detect_text_format,
	file_fingerprint,
	load_interrogator_file,
	load_spectra,
	read_asc,
	sniff_format,
	time_unit_from_header,
	with_time_unit,
)

def test_read_asc_basic(tmp_path):
	content = """Time	CH1	CH2
0,0	1,0	2,0
0,1	3,0	4,0
"""
	p = tmp_path / "sample.asc"
	p.write_text(content, encoding='utf-8')

	time_array, signals_array, ch_cols = read_asc(str(p))

	np.testing.assert_allclose(time_array, np.array([0.0, 0.1]))
	assert signals_array.shape == (2, 2)
	np.testing.assert_allclose(signals_array, np.array([[1.0, 2.0], [3.0, 4.0]]))
	assert ch_cols == ['CH1', 'CH2']


def _write(tmp_path, content, name="data.asc"):
	p = tmp_path / name
	p.write_text(content, encoding="utf-8")
	return p


@pytest.mark.parametrize("content, expected", [
	("Time\tCH1\n0,0\t1550,1\n", ("\t", ",")),
	("Time;CH1\n0,0;1550,1\n", (";", ",")),
	("Time,CH1\n0.0,1550.1\n", (",", ".")),
	("Time\tCH1\n0.0\t1550.1\n", ("\t", ".")),
])
def test_sniff_format(tmp_path, content, expected):
	assert sniff_format(_write(tmp_path, content)) == expected


def test_units_parsed_and_lost_peaks_kept(tmp_path):
	"""Zeros are exported as-is; cleaning is a separate, explicit step."""
	p = _write(tmp_path, "Time [s]\tCH_1 Sensor_1 [nm]\tCH_2 Sensor_1 [nm]\n"
	                     "0,00\t1550,1\t1545,2\n0,01\t0\t0\n0,02\t1550,1\t1545,2\n")
	data = load_interrogator_file(p)
	assert data.units == ["nm", "nm"]
	assert data.signals.shape == (3, 2)
	assert data.signals[1, 0] == 0.0


def test_trailing_separator_does_not_shift_columns(tmp_path):
	"""Interrogator export with a tab at the end of every data row (CRLF,
	scientific notation): columns must stay aligned with the header."""
	rows = [
		["Time  1 - default sample rate [s]", "CH_1 Sensor_1 [nm]", "CH_2 Sensor_1 [nm]", "CH_3 Sensor_1 [nm]"],
		["0", "1537,762523", "1541,466355", "1540,96271", ""],
		["0,020000000949949", "1537,762232", "1541,46649", "1540,962767", ""],
		["4,00000018998981E-02", "1537,761871", "1541,466495", "1540,962635", ""],
	]
	p = tmp_path / "trailing.ASC"
	p.write_bytes("".join("\t".join(r) + "\r\n" for r in rows).encode())
	data = load_interrogator_file(p)
	assert data.channels == ["CH_1 Sensor_1 [nm]", "CH_2 Sensor_1 [nm]", "CH_3 Sensor_1 [nm]"]
	np.testing.assert_allclose(data.time, [0.0, 0.02, 0.04], atol=1e-8)
	np.testing.assert_allclose(data.signals[0], [1537.762523, 1541.466355, 1540.96271])


def test_text_entries_become_nan(tmp_path):
	p = _write(tmp_path, "Time\tCH1\n0,0\t1550,1\n0,1\tN/A\n0,2\t1550,3\n")
	data = load_interrogator_file(p)
	assert np.isnan(data.signals[1, 0])
	assert data.signals[2, 0] == pytest.approx(1550.3)


def test_absolute_timestamps(tmp_path):
	p = _write(tmp_path, "Timestamp;CH1\n"
	                     "16/09/2026 10:23:38,000;1550,1\n"
	                     "16/09/2026 10:23:38,500;1550,2\n"
	                     "16/09/2026 10:23:40,000;1550,3\n")
	data = load_interrogator_file(p)
	np.testing.assert_allclose(data.time, [0.0, 0.5, 2.0])
	assert data.time_origin == "2026-09-16T10:23:38"


def test_time_only_wraps_midnight(tmp_path):
	p = _write(tmp_path, "Time\tCH1\n23:59:59.5\t1550,1\n00:00:00.5\t1550,2\n")
	data = load_interrogator_file(p)
	np.testing.assert_allclose(data.time, [0.0, 1.0])


def test_channels_without_ch_prefix(tmp_path):
	p = _write(tmp_path, "Tempo,Grade A,Grade B,Obs\n0.0,1550.1,1545.2,ok\n0.1,1550.2,1545.3,ok\n")
	data = load_interrogator_file(p)
	assert data.channels == ["Grade A", "Grade B"]


def test_missing_time_column_raises(tmp_path):
	p = _write(tmp_path, "Index\tCH1\n0\t1550,1\n")
	with pytest.raises(ValueError, match="coluna de tempo"):
		load_interrogator_file(p)


def test_file_fingerprint(tmp_path):
	p = _write(tmp_path, "Time\tCH1\n0,0\t1,0\n")
	fp = file_fingerprint(p)
	assert fp["file"] == "data.asc"
	assert fp["size_bytes"] == p.stat().st_size
	assert len(fp["sha256"]) == 64


# ── espectros e detecção de formato ───────────────────────────────────────────

def _osa_file(tmp_path, name="espectro.dat", n=400, encoding="utf-16", empty_trace=True):
	"""Exportação de OSA: UTF-16, sem cabeçalho, traços empilhados, vírgula decimal."""
	lines = []
	for i in range(n):
		lam = 1510 + i * 0.02
		lines.append(f"CH 1\t{i + 1}\t{lam:.3f}\t{60 + (i % 7):.5f}".replace(".", ","))
	if empty_trace:
		for i in range(n):
			lines.append(f"Subset 2\t{i + 1}\t\t")
	path = tmp_path / name
	path.write_bytes(("\r\n".join(lines) + "\r\n").encode(encoding))
	return path


def test_detects_utf16_osa_export(tmp_path):
	path = _osa_file(tmp_path)
	fmt = detect_text_format(path)
	assert fmt.encoding.startswith("utf-16") and fmt.sep == "\t"
	assert fmt.decimal == "," and not fmt.has_header
	assert classify_file(path) == "spectrum"


def test_load_spectra_drops_empty_traces(tmp_path):
	spectra = load_spectra(_osa_file(tmp_path))
	assert spectra.names == ["CH 1"], "o traço vazio 'Subset 2' é descartado"
	spectrum = spectra.spectra[0]
	assert spectrum.n_points == 400
	np.testing.assert_allclose(spectrum.wavelength[:2], [1510.0, 1510.02])


def test_spectrum_is_not_read_as_time_series(tmp_path):
	with pytest.raises(ValueError, match="espectro"):
		load_interrogator_file(_osa_file(tmp_path))


def test_wide_spectrum_with_header(tmp_path):
	rows = ["Wavelength [nm];Ar;Alcool"]
	rows += [f"{1530 + i * 0.01:.3f};{10 + i % 5};{12 + i % 3}".replace(".", ",") for i in range(300)]
	path = tmp_path / "espectros.csv"
	path.write_text("\n".join(rows), encoding="utf-8")

	spectra = load_spectra(path)
	assert spectra.names == ["Ar", "Alcool"]
	assert spectra.spectra[0].n_points == 300


def test_descending_wavelength_is_reordered(tmp_path):
	rows = [f"{1590 - i * 0.05:.3f}\t{20 + i % 4}" for i in range(300)]
	path = tmp_path / "desc.txt"
	path.write_text("\n".join(rows), encoding="utf-8")
	spectrum = load_spectra(path).spectra[0]
	assert spectrum.wavelength[0] < spectrum.wavelength[-1]


def test_preamble_lines_before_the_header(tmp_path):
	content = ("# Instrumento XYZ\n# 2026-10-07\n"
	           "Time [s];CH_1 [nm];CH_2 [nm]\n"
	           "0;1550,1;1545,2\n0,01;1550,2;1545,3\n0,02;1550,1;1545,2\n")
	path = tmp_path / "com_preambulo.prn"
	path.write_text(content, encoding="utf-8")

	fmt = detect_text_format(path)
	assert fmt.sep == ";" and fmt.has_header and fmt.skiprows == 2
	data = load_interrogator_file(path)
	assert data.channels == ["CH_1 [nm]", "CH_2 [nm]"]
	np.testing.assert_allclose(data.time, [0.0, 0.01, 0.02])


def test_whitespace_separated_file(tmp_path):
	content = "Time CH_1 CH_2\n0 1550.1 1545.2\n0.01 1550.2 1545.3\n0.02 1550.3 1545.4\n"
	path = tmp_path / "espacos.txt"
	path.write_text(content, encoding="utf-8")
	data = load_interrogator_file(path)
	assert data.channels == ["CH_1", "CH_2"]
	assert len(data.time) == 3


def test_latin1_file_with_accented_header(tmp_path):
	path = tmp_path / "latin.txt"
	path.write_bytes("Tempo [s]\tCanal Óptico [nm]\n0\t1550,1\n1\t1550,2\n".encode("latin-1"))
	data = load_interrogator_file(path)
	assert data.channels == ["Canal Óptico [nm]"]


def test_describe_file_reports_format_and_content(tmp_path):
	info = describe_file(_osa_file(tmp_path))
	assert info["kind"] == "spectrum"
	assert info["traces"] == ["CH 1"]
	assert info["wavelength_range"][0] == 1510.0
	assert "utf-16" in info["format"] and "tabulação" in info["format"]


# ── catman binário (.BIN) ────────────────────────────────────────────────────

def test_catman_binary_spectrum(tmp_path):
	from datetime import datetime
	from .catman_synthetic import fs22_spectrum

	path = fs22_spectrum(tmp_path, when=datetime(2026, 3, 2, 9, 30, 15, 250000))
	assert classify_file(path) == "spectrum"
	spectra = load_spectra(path)
	assert spectra.names == ["Spectrum CH1"] and spectra.intensity_unit == "dB"
	spectrum = spectra.spectra[0]
	assert spectrum.n_points == 4000
	np.testing.assert_allclose(spectrum.wavelength[[0, 1]], [1510.0, 1510.02])
	assert spectrum.wavelength[np.argmax(spectrum.intensity)] == pytest.approx(1530.0, abs=0.05)
	assert spectra.acquired == datetime(2026, 3, 2, 9, 30, 15, 250000)
	assert spectra.acquired_from == "header"

	info = describe_file(path)
	assert info["kind"] == "spectrum" and info["traces"] == ["Spectrum CH1"]
	assert info["wavelength_range"] == [1510.0, 1589.98] and "catman" in info["format"]
	with pytest.raises(ValueError, match="espectro"):
		load_interrogator_file(path)


def test_catman_traces_take_the_wavelength_of_their_own_channel(tmp_path):
	from .catman_synthetic import catman_bytes

	lam1, lam2 = np.linspace(1510, 1590, 500), np.linspace(1520, 1600, 500)
	path = tmp_path / "dois.bin"
	path.write_bytes(catman_bytes([
		("Wavelength CH1", "nm", lam1), ("Wavelength CH2", "nm", lam2),
		("Spectrum CH2", "dBm", np.full(500, 2.0)), ("Spectrum CH1", "dBm", np.full(500, 1.0)),
	], width=4))
	spectra = load_spectra(path)
	assert spectra.names == ["Spectrum CH2", "Spectrum CH1"] and spectra.intensity_unit == "dBm"
	assert spectra.get("Spectrum CH2").wavelength[0] == pytest.approx(1520.0)
	assert spectra.get("Spectrum CH1").wavelength[0] == pytest.approx(1510.0)


def test_catman_binary_problems_are_explained(tmp_path):
	from .catman_synthetic import catman_bytes, fs22_spectrum

	inteiro = fs22_spectrum(tmp_path).read_bytes()
	cortado = tmp_path / "cortado.BIN"
	cortado.write_bytes(inteiro[:len(inteiro) // 2])
	with pytest.raises(ValueError, match="incompleto"):
		load_spectra(cortado)

	serie = tmp_path / "serie.BIN"
	serie.write_bytes(catman_bytes([("Time", "s", np.arange(100.0)), ("CH_1 Sensor_1", "nm", np.full(100, 1550.0))]))
	assert classify_file(serie) == "timeseries"
	with pytest.raises(ValueError, match="Séries temporais em .BIN"):
		load_interrogator_file(serie)

	outro = tmp_path / "firmware.bin"
	outro.write_bytes(bytes(range(256)) * 8)
	with pytest.raises(ValueError, match="não é um binário do catman"):
		load_spectra(outro)


def test_a_spectrum_file_is_opened_once(tmp_path, monkeypatch):
    """Numa pasta sincronizada, abrir custa mais que ler: o espectro é lido de uma vez só."""
    import builtins
    import io

    from braggflow.io.reader import load_spectra

    arquivo = tmp_path / "amostra_09-30-15-250.txt"
    linhas = ["Data from amostra", "Date: Mon Mar 02 09:30:15 BRT 2026", ">>>>>Begin Spectral Data<<<<<"]
    linhas += [f"{400 + i * 0.5:.3f}\t{10 + (i % 7):.4f}".replace(".", ",") for i in range(300)]
    arquivo.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    esperado = load_spectra(arquivo)

    aberturas = []
    original = builtins.open

    def conta(alvo, *args, **kwargs):
        aberturas.append(str(alvo))
        return original(alvo, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", conta)
    monkeypatch.setattr(io, "open", conta)
    lido = load_spectra(arquivo)
    assert aberturas.count(str(arquivo)) == 1
    assert lido.acquired == esperado.acquired and lido.metadata == esperado.metadata
    np.testing.assert_array_equal(lido.spectra[0].intensity, esperado.spectra[0].intensity)


# ── unidade da coluna de tempo ───────────────────────────────────────────────

@pytest.mark.parametrize("coluna, unidade", [
	("Time [min]", "min"), ("Tempo (h)", "h"), ("Time [ms]", "ms"), ("Time [s]", "s"),
	("Time (sec)", "s"), ("Time", None), ("Timestamp [h:m:s]", None)])
def test_time_unit_comes_from_the_header(coluna, unidade):
	assert time_unit_from_header(coluna) == unidade


def test_a_time_column_in_minutes_is_read_in_seconds(tmp_path):
	p = _write(tmp_path, "Time [min]\tCH1\n0\t1550,1\n0,5\t1550,2\n2\t1550,3\n")
	data = load_interrogator_file(p)
	np.testing.assert_allclose(data.time, [0.0, 30.0, 120.0])
	assert data.time_unit == "min"


def test_without_a_unit_the_numbers_are_seconds_and_can_be_read_otherwise(tmp_path):
	p = _write(tmp_path, "Time\tCH1\n0\t1550,1\n1\t1550,2\n2\t1550,3\n")
	data = load_interrogator_file(p)
	assert data.time_unit == "s"
	np.testing.assert_allclose(with_time_unit(data, "h").time, [0.0, 3600.0, 7200.0])
	np.testing.assert_allclose(with_time_unit(data, "ms").time, [0.0, 0.001, 0.002])
	assert with_time_unit(data, "auto") is data
	np.testing.assert_allclose(data.time, [0.0, 1.0, 2.0])        # o original não muda
	# a escolha vale sobre a unidade do cabeçalho, não sobre segundos já convertidos
	minutos = load_interrogator_file(_write(tmp_path, "Time [min]\tCH1\n0\t1\n2\t1\n", "m.asc"))
	np.testing.assert_allclose(with_time_unit(minutos, "s").time, [0.0, 2.0])


def test_dates_and_times_ignore_the_chosen_unit(tmp_path):
	p = _write(tmp_path, "Timestamp;CH1\n16/09/2026 10:23:38,000;1550,1\n16/09/2026 10:23:40,000;1550,3\n")
	data = load_interrogator_file(p)
	assert data.time_unit is None
	np.testing.assert_allclose(with_time_unit(data, "min").time, [0.0, 2.0])


def test_an_unknown_time_unit_is_refused(tmp_path):
	data = load_interrogator_file(_write(tmp_path, "Time\tCH1\n0\t1550,1\n1\t1550,2\n"))
	with pytest.raises(ValueError, match="Unidade de tempo desconhecida"):
		with_time_unit(data, "dias")



def test_a_comma_decimal_that_only_shows_up_later_in_the_file_is_kept(tmp_path):
	"""As primeiras linhas só têm inteiros: o decimal sai delas como ponto, mas a vírgula vem depois."""
	linhas = ["Time\tCH1"] + [f"{i}\t1550" for i in range(80)] + ["80,5\t1550,25", "81\t1550,5"]
	data = load_interrogator_file(_write(tmp_path, "\n".join(linhas) + "\n"))
	np.testing.assert_allclose(data.time[-2:], [80.5, 81.0])
	np.testing.assert_allclose(data.signals[-2:, 0], [1550.25, 1550.5])
	assert np.isfinite(data.signals).all()


def test_a_point_decimal_file_with_a_comma_in_text_stays_point(tmp_path):
	linhas = ["Time\tCH1\tObs"] + [f"{i}.5\t1550.1\tok" for i in range(5)] + ["5.5\t1550.2\t1,2"]
	data = load_interrogator_file(_write(tmp_path, "\n".join(linhas) + "\n"))
	np.testing.assert_allclose(data.time, [0.5, 1.5, 2.5, 3.5, 4.5, 5.5])



def test_the_evolution_csv_of_the_spectra_tab_reads_as_a_time_series(tmp_path):
	"""O CSV que a aba Espectros baixa da evolução abre na aba Séries temporais."""
	p = _write(tmp_path, "Time [s];λ [nm];Δλ [nm];Intensidade [%];Profundidade [%];FWHM [nm];Arquivo;Gravado;Evento\n"
	                     "0;870,0123456;0;61,25;38,75;30,1;a.txt;2026-10-13 09:30:15.250;Ar\n"
	                     "75,5;866,01;-3,9923456;60,5;39,5;30,3;b.txt;2026-10-13 09:31:30.750;Água\n"
	                     "151;;;;;;c.txt;2026-10-13 09:32:46.250;Água\n", "evolucao_espectros.csv")
	assert classify_file(p) == "timeseries"
	dados = load_interrogator_file(p)
	assert dados.channels == ["λ [nm]", "Δλ [nm]", "Intensidade [%]", "Profundidade [%]", "FWHM [nm]"]
	assert dados.units == ["nm", "nm", "%", "%", "nm"]
	np.testing.assert_allclose(dados.time, [0.0, 75.5, 151.0])
	np.testing.assert_allclose(dados.signals[:2, 0], [870.0123456, 866.01])
	assert np.isnan(dados.signals[2]).all(), "espectro sem vale: linha vazia, não erro"


def test_a_table_whose_first_rows_have_no_readings_is_still_read(tmp_path):
	"""
	An evolution CSV whose first spectra had no valley: in the first ~60 lines
	(all the format detection sees) only the time and the text columns are
	filled. Those rows are data rows with missing readings, not a preamble.
	"""
	linhas = ["Time [s],λ [nm],Δλ [nm],File,Recorded,Event"]
	linhas += [f"{3 * i},,,f{i}.txt,2026-11-23 10:{i // 20:02d}:00.000,Ar" for i in range(80)]
	linhas += [f"{3 * i},{560 + 0.5 * (i - 80)},{0.5 * (i - 80)},f{i}.txt,2026-11-23 10:{i // 20:02d}:00.000,Água"
	           for i in range(80, 100)]
	p = _write(tmp_path, "\n".join(linhas) + "\n", "evolucao_espectros.csv")
	assert classify_file(p) == "timeseries"
	dados = load_interrogator_file(p)
	assert dados.channels == ["λ [nm]", "Δλ [nm]"]
	np.testing.assert_array_equal(dados.time, 3.0 * np.arange(100))
	assert np.isnan(dados.signals[:80]).all(), "no valley: missing readings stay NaN"
	np.testing.assert_allclose(dados.signals[80:, 0], 560 + 0.5 * np.arange(20), rtol=0, atol=1e-12)
	np.testing.assert_allclose(dados.signals[80:, 1], 0.5 * np.arange(20), rtol=0, atol=1e-12)

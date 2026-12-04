"""
Leitura de arquivos de interrogador e analisador de espectro.

O formato é detectado sozinho: codificação (UTF-8, UTF-8 com BOM, UTF-16 LE/BE,
Latin-1), separador (tabulação, ponto e vírgula, vírgula ou espaços), marca
decimal (ponto ou vírgula), linhas de cabeçalho do equipamento e presença ou
não de nomes de coluna. Qualquer extensão de texto serve (.ASC, .txt, .csv,
.dat, .tsv, .prn…).

Dois tipos de conteúdo são reconhecidos:

* ``timeseries`` – comprimento de onda de pico de cada canal ao longo do tempo,
  que é o que o ``OpticalPipeline`` processa (:func:`load_interrogator_file`).
* ``spectrum`` – espectro óptico, intensidade por comprimento de onda, um ou
  mais traços por arquivo (:func:`load_spectra`): analisadores de espectro
  (OSA) e espectrômetros UV-VIS-NIR (OceanView/SpectraSuite, com ou sem o
  cabeçalho ``>>>>>Begin Spectral Data<<<<<``). O instante da aquisição vem
  do cabeçalho (``Date: ...``) ou do nome do arquivo (``..._09-30-15-250``).

Espectros também podem vir no binário do catman (HBM, ``.BIN``), reconhecido
pelo identificador no começo do arquivo (:func:`read_catman_binary`).
"""

import codecs
import hashlib
import io
import re
import struct
import warnings
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from ..i18n import tr
from .processed import split_unit

# Prefixos de nome de coluna reconhecidos como eixo de tempo
TIME_PREFIXES = ("time", "tempo", "timestamp", "datetime", "date")

# Faixa óptica (nm) usada para reconhecer uma coluna de comprimento de onda:
# do UV dos espectrômetros (~200 nm) ao infravermelho dos OSA (até 2500 nm)
WAVELENGTH_RANGE = (150.0, 2500.0)
# Picos de FBG ficam nesta faixa e variam pouco: num arquivo sem cabeçalho,
# várias colunas assim indicam série temporal, mesmo que a 1ª coluna (tempo)
# cresça em passos regulares como um eixo de comprimento de onda
FBG_PEAK_RANGE = (1000.0, 2000.0)

_WHITESPACE_SEP = r"\s+"
_SEPARATORS = ("\t", ";", ",", _WHITESPACE_SEP)
_HEAD_BYTES = 1 << 16
_NUMBER_RE = re.compile(r"^[+-]?(\d+[.,]?\d*|[.,]\d+)([eE][+-]?\d+)?$")


# ─────────────────────────────────────────────────────────────────────────────
# Dados
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class TextFormat:
    """Como o arquivo de texto está escrito."""

    encoding: str = "utf-8"
    sep: str = "\t"
    decimal: str = "."
    has_header: bool = True
    skiprows: int = 0      # linhas de preâmbulo antes da tabela

    @property
    def is_regex_sep(self) -> bool:
        return self.sep == r"\s+"

    def describe(self) -> str:
        names = {"\t": "tabulação", ";": "ponto e vírgula", ",": "vírgula",
                 r"\s+": "espaços"}
        return (f"{self.encoding}, separado por {names.get(self.sep, self.sep)}, "
                f"decimal '{self.decimal}'"
                f"{', com cabeçalho' if self.has_header else ', sem cabeçalho'}")


@dataclass
class InterrogatorData:
    """Série temporal: comprimento de onda de pico de cada canal."""

    time: np.ndarray                   # segundos (relativos a time_origin)
    signals: np.ndarray                # (n_amostras, n_canais)
    channels: List[str]                # nomes das colunas do arquivo
    units: List[Optional[str]]         # unidade lida do cabeçalho, ex.: 'nm'
    time_origin: Optional[str] = None  # instante da primeira amostra, se houver
    # Unidade dos números da coluna de tempo (ms, s, min, h), já convertidos
    # em segundos em ``time``; None quando o tempo veio de datas e horas
    time_unit: Optional[str] = "s"


# Quantos segundos vale cada unidade de tempo aceita
TIME_UNITS = {"ms": 1e-3, "s": 1.0, "min": 60.0, "h": 3600.0}

_TIME_UNIT_ALIASES = {
    "ms": "ms", "msec": "ms", "millisecond": "ms", "milliseconds": "ms", "milissegundos": "ms",
    "s": "s", "sec": "s", "secs": "s", "second": "s", "seconds": "s", "seg": "s", "segundos": "s",
    "min": "min", "mins": "min", "minute": "min", "minutes": "min", "minutos": "min",
    "h": "h", "hr": "h", "hrs": "h", "hour": "h", "hours": "h", "hora": "h", "horas": "h",
}
_HEADER_UNIT = re.compile(r"[\[(]\s*([^\[\]()]+?)\s*[\])]\s*$")


def time_unit_from_header(column) -> Optional[str]:
    """``'Time [min]'`` ou ``'Tempo (h)'`` -> ``'min'``/``'h'``; sem unidade conhecida, None."""
    achado = _HEADER_UNIT.search(str(column))
    return _TIME_UNIT_ALIASES.get(achado.group(1).lower()) if achado else None


def with_time_unit(data: "InterrogatorData", unit: Optional[str]) -> "InterrogatorData":
    """
    Os mesmos dados com os números da coluna de tempo lidos em ``unit``
    (``'ms'``, ``'s'``, ``'min'`` ou ``'h'``) em vez da unidade detectada.
    ``None``, ``''`` ou ``'auto'`` mantêm a detectada; um tempo que veio de
    datas e horas não muda.
    """
    if unit in (None, "", "auto") or data.time_unit is None or unit == data.time_unit:
        return data
    if unit not in TIME_UNITS:
        raise ValueError(tr("reader.badTimeUnit", unit=unit))
    fator = TIME_UNITS[unit] / TIME_UNITS[data.time_unit]
    return replace(data, time=data.time * fator, time_unit=unit)


def concat_plan(datasets: List[InterrogatorData]) -> List[dict]:
    """
    Onde cada arquivo entra na linha do tempo da concatenação, na ordem
    recebida: ``{index, n_samples, duration, start, end, step, gap, source}``.

    Quando os arquivos trazem data e hora, o intervalo entre eles é o tempo
    real que passou entre as aquisições (``source='relógio'``); sem isso, ou
    se as horas não forem coerentes, cada arquivo começa logo onde o anterior
    parou, mantendo o passo de amostragem (``source='sequência'``).
    """
    _check_same_channels(datasets)

    plano, fim_anterior, inicio_absoluto = [], 0.0, _to_datetime(datasets[0].time_origin)
    for i, dados in enumerate(datasets):
        passo = float(np.median(np.diff(dados.time))) if len(dados.time) > 1 else 0.0
        duracao = float(dados.time[-1] - dados.time[0])

        if i == 0:
            inicio, origem = 0.0, "início"
        else:
            inicio, origem = fim_anterior + max(plano[-1]["step"], 0.0), "sequência"
            instante = _to_datetime(dados.time_origin)
            if inicio_absoluto is not None and instante is not None:
                pelo_relogio = (instante - inicio_absoluto).total_seconds()
                if pelo_relogio >= inicio:      # respeita a pausa real entre ensaios
                    inicio, origem = pelo_relogio, "relógio"

        plano.append({
            "index": i,
            "n_samples": int(len(dados.time)),
            "duration": duracao,
            "start": inicio,
            "end": inicio + duracao,
            "step": passo,
            "gap": None if i == 0 else inicio - fim_anterior,
            "source": origem,
        })
        fim_anterior = inicio + duracao
    return plano


def _check_same_channels(datasets: List[InterrogatorData]) -> None:
    datasets = [d for d in datasets if len(d.time)]
    if not datasets:
        raise ValueError(tr("reader.nothingToJoin"))
    base = datasets[0]
    for outro in datasets[1:]:
        if outro.channels != base.channels:
            faltando = set(base.channels) ^ set(outro.channels)
            raise ValueError(tr("reader.channelsDiffer",
                                channels=sorted(faltando) or tr("reader.columnOrder")))


def concatenate(datasets: List[InterrogatorData]) -> Tuple[InterrogatorData, List[float]]:
    """
    Junta arquivos de um mesmo ensaio num sinal contínuo, na ordem recebida,
    seguindo :func:`concat_plan`.

    Retorna ``(dados, junções)``, com os instantes em que um arquivo termina
    e o seguinte começa — úteis para marcar as emendas no gráfico.
    """
    datasets = [d for d in datasets if len(d.time)]
    if not datasets:
        raise ValueError(tr("reader.nothingToJoin"))
    if len(datasets) == 1:
        return datasets[0], []

    plano = concat_plan(datasets)
    tempos = [dados.time - float(dados.time[0]) + parte["start"]
              for dados, parte in zip(datasets, plano)]

    juntos = InterrogatorData(
        time=np.concatenate(tempos),
        signals=np.vstack([d.signals for d in datasets]),
        channels=list(datasets[0].channels),
        units=list(datasets[0].units),
        time_origin=datasets[0].time_origin,
    )
    return juntos, [parte["start"] for parte in plano[1:]]


def _to_datetime(valor: Optional[str]):
    if not valor:
        return None
    try:
        return datetime.fromisoformat(valor)
    except ValueError:
        return None


@dataclass
class Spectrum:
    """Um traço espectral: intensidade por comprimento de onda."""

    name: str
    wavelength: np.ndarray   # nm, crescente
    intensity: np.ndarray

    @property
    def n_points(self) -> int:
        return len(self.wavelength)


@dataclass
class SpectrumSet:
    """Todos os traços de um arquivo de espectro."""

    spectra: List[Spectrum] = field(default_factory=list)
    source: str = ""
    intensity_unit: str = "a.u."
    acquired: Optional[datetime] = None   # instante da aquisição, se conhecido
    acquired_from: str = ""               # "header", "header+filename" ou "filename"
    metadata: Dict[str, str] = field(default_factory=dict)   # "chave: valor" do cabeçalho

    @property
    def names(self) -> List[str]:
        return [s.name for s in self.spectra]

    def get(self, name: str) -> Optional[Spectrum]:
        return next((s for s in self.spectra if s.name == name), None)


# ─────────────────────────────────────────────────────────────────────────────
# Detecção de formato
# ─────────────────────────────────────────────────────────────────────────────

def _detect_encoding(raw: bytes) -> str:
    if raw.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    if raw.startswith(codecs.BOM_UTF16_LE) or raw.startswith(codecs.BOM_UTF16_BE):
        return "utf-16"
    # UTF-16 sem BOM: metade dos bytes é nula
    if raw[:4096].count(0) > len(raw[:4096]) * 0.2:
        even_zeros = raw[:4096:2].count(0)
        odd_zeros = raw[1:4096:2].count(0)
        return "utf-16-be" if even_zeros > odd_zeros else "utf-16-le"
    try:
        raw.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        return "latin-1"


def _split(line: str, sep: str) -> List[str]:
    return re.split(sep, line.strip()) if sep == r"\s+" else line.rstrip("\r\n").split(sep)


def _is_number(text: str) -> bool:
    return bool(_NUMBER_RE.match(text.strip()))


def _looks_like_data(fields: List[str]) -> bool:
    """Linha de dados: pelo menos metade dos campos preenchidos são números."""
    filled = [f for f in fields if f.strip()]
    if len(filled) < 2:
        return False
    numeric = sum(_is_number(f) for f in filled)
    return numeric >= max(1, len(filled) // 2)


def _sparse_data_row(fields: List[str], n_fields: int) -> bool:
    """
    A table row whose readings are missing: it starts with a number (the time)
    and has the table's field count, but most cells are empty or text. An
    evolution CSV whose first spectra had no valley starts like this
    ("0,,,,file.txt,2026-11-23 10:19:31,Ar") for as many lines as the format
    detection reads; _looks_like_data alone would call it a preamble.
    """
    return (len(fields) >= 2 and abs(len(fields) - n_fields) <= 1
            and bool(fields[0].strip()) and _is_number(fields[0]))


def detect_text_format(path, max_lines: int = 60, raw: Optional[bytes] = None) -> TextFormat:
    """
    Descobre codificação, separador, decimal e cabeçalho de um arquivo.
    ``raw``: o conteúdo já lido, para não abrir o arquivo de novo.
    """
    if Path(path).suffix.lower() == ".bin":
        raise ValueError(tr("reader.notCatman", name=Path(path).name))   # binário que não é do catman
    if raw is None:
        with open(path, "rb") as f:
            raw = f.read(_HEAD_BYTES)
    raw = raw[:_HEAD_BYTES]
    if not raw.strip():
        raise ValueError(tr("reader.emptyFile"))

    encoding = _detect_encoding(raw)
    text = raw.decode(encoding, errors="replace")
    # Linhas em branco ficam fora da análise, mas o skiprows do pandas conta
    # todas as linhas do arquivo: ``numbers`` guarda a posição real de cada uma.
    numbered = [(i, line) for i, line in enumerate(text.splitlines()[:max_lines]) if line.strip()]
    if not numbered:
        raise ValueError(tr("reader.noDataLines"))
    # a última linha pode estar cortada pelo limite de leitura
    if len(numbered) > 2:
        numbered = numbered[:-1]
    numbers = [i for i, _ in numbered]
    lines = [line for _, line in numbered]

    # Delimitadores explícitos têm prioridade sobre espaços: um rótulo como
    # "CH 1" não pode acabar partido em duas colunas.
    # Vale a ordem de prioridade, não o número de colunas: a vírgula decimal
    # parte a linha em mais pedaços que a tabulação e venceria no critério
    # errado. Espaços ficam por último, para não quebrar rótulos como "CH 1".
    candidates = []
    for candidate in _SEPARATORS:
        # Linhas de comentário ou título do equipamento não têm o separador;
        # elas ficam de fora da conta para não derrubar a consistência.
        counts = [n for n in (len(_split(line, candidate)) for line in lines) if n >= 2]
        if len(counts) < max(2, len(lines) // 3):
            continue
        median = int(np.median(counts))
        if median < 2:
            continue
        # ±1 campo: o cabeçalho costuma ter um a menos que as linhas de dados,
        # que terminam com um separador sobrando.
        consistency = sum(abs(c - median) <= 1 for c in counts) / len(counts)
        if consistency >= 0.7:
            candidates.append((candidate, consistency, median))
            if consistency >= 0.9:
                break       # o primeiro assim, na ordem de prioridade, é o escolhido

    if not candidates:
        raise ValueError(tr("reader.noSeparator"))
    sep = next((c for c, consistency, _ in candidates if consistency >= 0.9),
               max(candidates, key=lambda item: item[1:])[0])

    rows = [_split(line, sep) for line in lines]
    n_fields = next(m for c, _, m in candidates if c == sep)
    first_data = next((i for i, fields in enumerate(rows)
                       if _looks_like_data(fields) or _sparse_data_row(fields, n_fields)), None)
    if first_data is None:
        raise ValueError(tr("reader.noNumericLines"))

    # Linhas de dados costumam terminar com um separador sobrando, então o
    # cabeçalho pode ter um campo a menos que elas.
    # Um campo só não é cabeçalho: é título ou marcador do equipamento, como
    # ">>>>>Begin Spectral Data<<<<<" do OceanView antes de duas colunas.
    previous = rows[first_data - 1] if first_data > 0 else []
    has_header = (len([f for f in previous if f.strip()]) >= 2
                  and not _looks_like_data(previous)
                  and abs(len(previous) - len(rows[first_data])) <= 1)
    skiprows = numbers[first_data - 1] if has_header else numbers[first_data]

    decimal = "."
    data_text = " ".join(" ".join(r) for r in rows[first_data:])
    if sep != "," and re.search(r"\d,\d", data_text):
        decimal = ","
    return TextFormat(encoding=encoding, sep=sep, decimal=decimal,
                      has_header=has_header, skiprows=skiprows)


def sniff_format(path, n_lines: int = 60) -> Tuple[str, str]:
    """Separador e marca decimal (compatibilidade com o uso antigo)."""
    fmt = detect_text_format(path, max_lines=n_lines)
    return fmt.sep, fmt.decimal


def read_table(path, fmt: Optional[TextFormat] = None, nrows: Optional[int] = None,
               raw: Optional[bytes] = None) -> Tuple[pd.DataFrame, TextFormat]:
    """
    Lê o arquivo como tabela, detectando o formato quando não informado.
    ``nrows`` limita a leitura, para espiar um arquivo grande. ``raw``: o
    conteúdo já lido, para não abrir o arquivo de novo.
    """
    fmt = fmt or detect_text_format(path, raw=raw)
    try:
        df = pd.read_csv(
            path if raw is None else io.BytesIO(raw),
            sep=fmt.sep,
            decimal=fmt.decimal,
            engine="python" if fmt.is_regex_sep else "c",
            header=0 if fmt.has_header else None,
            skiprows=fmt.skiprows,
            index_col=False,  # linhas que terminam com separador não viram índice
            encoding=fmt.encoding,
            encoding_errors="replace",
            nrows=nrows,
        )
    except Exception as e:
        raise IOError(f"Erro ao ler o arquivo: {e}") from e

    # O decimal veio das primeiras linhas; uma coluna que só tem vírgula
    # decimal mais adiante ("0" no começo, "0,5" depois) chega como texto e
    # perderia esses valores. Vale a vírgula quando é o único decimal dela.
    if fmt.decimal == "." and fmt.sep != "," and any(
            _comma_decimal(df[c]) for c in df.columns if not pd.api.types.is_numeric_dtype(df[c])):
        fmt = replace(fmt, decimal=",")
    preenchidas = df.notna().to_numpy().any(axis=0)
    if not preenchidas.all():
        df = df.loc[:, preenchidas]        # colunas vazias (separador sobrando no fim da linha)
    if fmt.has_header:
        df.columns = [str(c).strip() for c in df.columns]
    else:
        df.columns = [f"col_{i + 1}" for i in range(df.shape[1])]
    if df.empty:
        raise ValueError(tr("reader.noData"))
    return df, fmt


# ─────────────────────────────────────────────────────────────────────────────
# Classificação do conteúdo
# ─────────────────────────────────────────────────────────────────────────────

def _comma_decimal(column: pd.Series) -> bool:
    """Se a coluna de texto tem números com vírgula decimal e nenhum com ponto."""
    texto = column.dropna().astype(str).str.strip()
    return bool(texto.str.fullmatch(r"[-+]?\d+,\d+(?:[eE][-+]?\d+)?").any()
                and not texto.str.contains(r"\d\.\d").any())


def _to_float(column: pd.Series, decimal: str) -> np.ndarray:
    """Coluna como float; textos (ex.: 'N/A') viram NaN."""
    if pd.api.types.is_numeric_dtype(column):
        return column.to_numpy(dtype=float)
    text = column.astype(str).str.strip()
    if decimal == ",":
        text = text.str.replace(",", ".", regex=False)
    return pd.to_numeric(text, errors="coerce").to_numpy(dtype=float)


def _numeric_columns(df: pd.DataFrame, decimal: str) -> Dict[str, np.ndarray]:
    """
    Colunas numéricas, já convertidas. O que conta é a fração de células
    *preenchidas* que são números: em exportações de OSA metade das linhas
    pertence a um traço vazio, e a coluna continua sendo numérica.
    """
    numeric = {}
    for name in df.columns:
        column = df[name]
        if pd.api.types.is_numeric_dtype(column):
            values = column.to_numpy(dtype=float)
            filled = ~np.isnan(values)
        else:
            values = _to_float(column, decimal)
            filled = (column.astype(str).str.strip() != "").to_numpy()
        if filled.sum() < 2:
            continue
        if np.isfinite(values[filled]).mean() > 0.8:
            numeric[name] = values
    return numeric


def _label_column(df: pd.DataFrame, numeric: Dict[str, np.ndarray]) -> Optional[str]:
    """Coluna de texto com poucos valores distintos (nome do traço)."""
    for name in df.columns:
        if name in numeric:
            continue
        values = df[name].astype(str).str.strip()
        if 0 < values.nunique() <= 50:
            return name
    return None


def _is_wavelength(values: np.ndarray) -> bool:
    """Valores dentro da faixa óptica e sempre crescentes (ou decrescentes)."""
    finite = values[np.isfinite(values)]
    if len(finite) < 10:
        return False
    low, high = WAVELENGTH_RANGE
    if not (low <= finite.min() and finite.max() <= high):
        return False              # inclui o tempo, que começa em 0
    if abs(finite[-1] - finite[0]) < 1.0:
        return False              # um canal de FBG varia bem menos de 1 nm
    diffs = np.diff(finite)
    if not (np.all(diffs > 0) or np.all(diffs < 0)):
        return False
    # Grade regular, tolerando o arredondamento do arquivo (passos de 2 e 3 pm
    # num espectro gravado com três casas decimais, por exemplo).
    step = np.median(diffs)
    if step == 0:
        return False
    ratio = diffs / step
    return bool(np.mean((ratio > 0.2) & (ratio < 5.0)) > 0.95)


def classify_table(df: pd.DataFrame, fmt: TextFormat) -> str:
    """``'timeseries'`` ou ``'spectrum'`` conforme o conteúdo da tabela."""
    if any(str(c).lower().startswith(TIME_PREFIXES) for c in df.columns):
        return "timeseries"

    numeric = _numeric_columns(df, fmt.decimal)
    if len(numeric) < 2:
        return "timeseries"

    label = _label_column(df, numeric)
    if label is not None:
        first = df[label].astype(str).str.strip().iloc[0]
        mask = (df[label].astype(str).str.strip() == first).to_numpy()
        if any(_is_wavelength(values[mask]) for values in numeric.values()):
            return "spectrum"
        return "timeseries"

    # Duas ou mais colunas, todas com cara de pico de FBG: interrogador sem
    # cabeçalho. Uma coluna só pode ser a intensidade de um dark ou de uma
    # fonte, que também fica quase parada na casa dos milhares de contagens.
    outras = list(numeric.values())[1:]
    if len(outras) >= 2 and all(_looks_like_fbg_peaks(v) for v in outras):
        return "timeseries"
    return "spectrum" if any(_is_wavelength(v) for v in numeric.values()) else "timeseries"


def _looks_like_fbg_peaks(values: np.ndarray) -> bool:
    """Coluna de pico de FBG: na faixa de 1000–2000 nm e quase parada (< 20 nm)."""
    finite = values[np.isfinite(values) & (values > 0)]   # 0 = pico perdido
    if len(finite) < 10:
        return False
    low, high = FBG_PEAK_RANGE
    return bool(low <= np.median(finite) <= high and np.ptp(finite) < 20.0)


def classify_file(path, nrows: int = 2000) -> str:
    """Tipo do conteúdo lendo só o começo do arquivo (listagens rápidas)."""
    if is_catman_binary(path):
        return _classify_catman(read_catman_binary(path)[0])
    df, fmt = read_table(path, nrows=nrows)
    return classify_table(df, fmt)


def describe_file(path) -> dict:
    """Resumo do arquivo para a interface: tipo, formato e colunas."""
    if is_catman_binary(path):
        return _describe_catman(path)
    df, fmt = read_table(path)
    kind = classify_table(df, fmt)
    info = {
        "kind": kind,
        "format": fmt.describe(),
        "encoding": fmt.encoding,
        "columns": [str(c) for c in df.columns],
        "n_rows": int(len(df)),
    }
    if kind == "spectrum":
        spectra = _spectra_from_table(df, fmt, Path(path).name)
        info["traces"] = spectra.names
        if spectra.spectra:
            first = spectra.spectra[0]
            info["wavelength_range"] = [round(float(first.wavelength[0]), 3),
                                        round(float(first.wavelength[-1]), 3)]
            info["n_points"] = first.n_points
    else:
        info["channels"] = [c for c in df.columns
                            if str(c).upper().startswith("CH")] or info["columns"][1:]
    return info


# ─────────────────────────────────────────────────────────────────────────────
# Série temporal (pico por canal)
# ─────────────────────────────────────────────────────────────────────────────

def parse_time_column(values: pd.Series) -> Tuple[np.ndarray, Optional[str]]:
    """
    Converte a coluna de tempo em segundos.

    Colunas numéricas passam direto (já em segundos). Colunas de texto são
    lidas como data e hora (ISO ou dia/mês/ano, ou só hora) e convertidas em
    segundos desde a primeira amostra; o instante inicial é devolvido. Horas
    que passam da meia-noite são desdobradas. Valores ilegíveis viram NaN.
    """
    segundos, origem, _ = _parse_time(values)
    return segundos, origem


def _parse_time(values: pd.Series) -> Tuple[np.ndarray, Optional[str], bool]:
    """:func:`parse_time_column` e se a coluna era de números (True) ou de datas e horas."""
    if pd.api.types.is_numeric_dtype(values):
        return values.to_numpy(dtype=float), None, True

    text = values.astype(str).str.strip().str.replace(",", ".", regex=False)
    numeric = pd.to_numeric(text, errors="coerce")
    if numeric.notna().mean() >= 0.9:
        return numeric.to_numpy(dtype=float), None, True

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        stamps = pd.to_datetime(text, dayfirst=True, errors="coerce")

    valid = stamps.notna().to_numpy()
    if not valid.any():
        raise ValueError(tr("reader.badTimeColumn"))

    first = stamps[valid].iloc[0]
    seconds = np.full(len(stamps), np.nan)
    seconds[valid] = (stamps[valid] - first).dt.total_seconds().to_numpy()

    time_only = re.match(r"^\d{1,2}:\d{2}", text[valid].iloc[0]) is not None
    if time_only:
        finite = np.flatnonzero(valid)
        wraps = np.concatenate([[0], np.cumsum(np.diff(seconds[finite]) < -43200)])
        seconds[finite] += 86400.0 * wraps
        return seconds, None, False
    return seconds, first.isoformat(), False


def load_interrogator_file(path) -> InterrogatorData:
    """
    Lê a série temporal de picos de um interrogador.

    * A coluna de tempo é a primeira cujo nome começa com Time/Tempo/
      Timestamp/Date; sem cabeçalho, a primeira coluna numérica. Números
      estão em segundos, salvo outra unidade no cabeçalho (``Time [min]``,
      ``Tempo (h)``, ``Time [ms]``); :func:`with_time_unit` corrige uma
      unidade detectada errado.
    * Os canais são as colunas que começam com ``CH``; não havendo nenhuma,
      todas as outras colunas numéricas.
    * Os valores saem como foram exportados: picos perdidos (0) são tratados
      por :func:`braggflow.processing.cleaning.mark_invalid_peaks`.
    """
    if is_catman_binary(path):
        if _classify_catman(read_catman_binary(path)[0]) == "spectrum":
            raise ValueError(tr("reader.isSpectrum", name=Path(path).name))
        raise ValueError(tr("reader.catmanSeries", name=Path(path).name))
    df, fmt = read_table(path)
    if classify_table(df, fmt) == "spectrum":
        raise ValueError(
            tr("reader.isSpectrum", name=Path(path).name)
        )

    time_col = next(
        (c for prefix in TIME_PREFIXES for c in df.columns if str(c).lower().startswith(prefix)),
        None,
    )
    numeric = _numeric_columns(df, fmt.decimal)
    if time_col is None:
        time_col = next(iter(numeric), None)
        if time_col is None:
            raise ValueError(tr("reader.noTimeColumn"))

    ch_cols = [c for c in df.columns if str(c).upper().startswith("CH")]
    if not ch_cols:
        ch_cols = [c for c in numeric if c != time_col]
    if not ch_cols:
        raise ValueError(tr("reader.noChannelColumn"))

    time_array, origin, numerico = _parse_time(df[time_col])
    time_unit = (time_unit_from_header(time_col) or "s") if numerico else None
    if time_unit:
        time_array = time_array * TIME_UNITS[time_unit]
    keep = np.isfinite(time_array)
    signals = np.column_stack([_to_float(df[c], fmt.decimal) for c in ch_cols])
    units = [split_unit(str(c))[1] or "nm" for c in ch_cols]

    return InterrogatorData(
        time=time_array[keep],
        signals=signals[keep],
        channels=[str(c) for c in ch_cols],
        units=units,
        time_origin=origin,
        time_unit=time_unit,
    )


def read_asc(ascfile):
    """Lê um arquivo de interrogador e devolve ``(tempo, sinais, canais)``."""
    data = load_interrogator_file(ascfile)
    return data.time, data.signals, data.channels


# ─────────────────────────────────────────────────────────────────────────────
# Espectros
# ─────────────────────────────────────────────────────────────────────────────

def _make_spectrum(name: str, wavelength: np.ndarray, intensity: np.ndarray) -> Optional[Spectrum]:
    valid = np.isfinite(wavelength) & np.isfinite(intensity)
    if valid.sum() < 2:
        return None  # traço vazio (ex.: 'Subset 2' em exportações de OSA)
    wavelength, intensity = wavelength[valid], intensity[valid]
    if wavelength[0] > wavelength[-1]:
        wavelength, intensity = wavelength[::-1], intensity[::-1]
    return Spectrum(name=name.strip() or "Traço", wavelength=wavelength, intensity=intensity)


def _spectra_from_table(df: pd.DataFrame, fmt: TextFormat, source: str) -> SpectrumSet:
    numeric = _numeric_columns(df, fmt.decimal)
    if len(numeric) < 2:
        raise ValueError(tr("reader.noSpectrumColumns"))

    label = _label_column(df, numeric)
    spectra: List[Spectrum] = []

    if label is not None:
        labels = df[label].astype(str).str.strip().to_numpy()
        for name in dict.fromkeys(labels):           # mantém a ordem do arquivo
            mask = labels == name
            columns = list(numeric)
            lam_col = next((c for c in columns if _is_wavelength(numeric[c][mask])), None)
            if lam_col is None:
                continue
            after = columns[columns.index(lam_col) + 1:]
            int_col = after[0] if after else next((c for c in columns if c != lam_col), None)
            if int_col is None:
                continue
            spectrum = _make_spectrum(name, numeric[lam_col][mask], numeric[int_col][mask])
            if spectrum:
                spectra.append(spectrum)
    else:
        columns = list(numeric)
        lam_col = next((c for c in columns if _is_wavelength(numeric[c])), columns[0])
        for i, name in enumerate([c for c in columns if c != lam_col], start=1):
            label_name = str(name) if fmt.has_header else f"Traço {i}"
            spectrum = _make_spectrum(label_name, numeric[lam_col], numeric[name])
            if spectrum:
                spectra.append(spectrum)

    if not spectra:
        raise ValueError(tr("reader.noSpectrumTrace"))
    return SpectrumSet(spectra=spectra, source=source)


_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), start=1)}
# Sistemas em português: fev, abr, mai, ago, set, out, dez (os outros coincidem)
_MONTHS.update({m: i for i, m in enumerate(
    ("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"), start=1)})
# "Mon Mar 02 09:30:15 BRT 2026" (OceanView/SpectraSuite); o fuso é ignorado
_HEADER_DATE = re.compile(
    r"^(?:\w{3}\s+)?(\w{3})\s+(\d{1,2})\s+(\d{1,2}):(\d{2}):(\d{2})(?:\s+[A-Za-z][\w+:-]*)?\s+(\d{4})$")
# "..._09-30-15-250" no fim do nome: hora, minuto, segundo e milissegundo
_FILENAME_TIME = re.compile(r"(?:^|[_\s-])(\d{2})-(\d{2})-(\d{2})(?:-(\d{1,3}))?$")


def read_preamble(path, fmt: Optional[TextFormat] = None, raw: Optional[bytes] = None) -> Dict[str, str]:
    """Linhas ``chave: valor`` antes da tabela (cabeçalho do equipamento)."""
    fmt = fmt or detect_text_format(path, raw=raw)
    if not fmt.skiprows:
        return {}
    aberto = (open(path, "r", encoding=fmt.encoding, errors="replace") if raw is None
              else io.TextIOWrapper(io.BytesIO(raw), encoding=fmt.encoding, errors="replace"))
    with aberto as f:
        lines = [next(f, "") for _ in range(fmt.skiprows)]
    meta = {}
    for line in lines:
        key, sep, value = line.strip().partition(":")
        if sep and key.strip() and len(key) <= 60:
            meta[key.strip()] = value.strip()
    return meta


def _parse_header_date(text: str) -> Optional[datetime]:
    text = text.strip()
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        pass
    m = _HEADER_DATE.match(text)
    if not m or m.group(1).lower() not in _MONTHS:
        return None
    mon, day, hh, mm, ss, year = m.groups()
    try:
        return datetime(int(year), _MONTHS[mon.lower()], int(day), int(hh), int(mm), int(ss))
    except ValueError:
        return None


def acquisition_time(path, metadata: Optional[Dict[str, str]] = None):
    """
    Instante em que o espectro foi gravado: ``(datetime, origem)``.

    O cabeçalho (``Date: ...``) dá data e hora até o segundo. O nome do
    arquivo (``..._09-30-15-250``) dá a hora com milissegundos, mas não a
    data: quando os dois existem e batem no segundo, os milissegundos do nome
    completam o cabeçalho; sem cabeçalho, a data fica 1900-01-01 e só a hora
    vale (serve para ordenar e medir intervalos no mesmo dia).
    Devolve ``(None, "")`` quando nenhum dos dois existe.
    """
    header = None
    for key, value in (metadata or {}).items():
        if key.lower() in ("date", "data", "timestamp", "acquisition time"):
            header = _parse_header_date(value)
            if header:
                break

    m = _FILENAME_TIME.search(Path(path).stem)
    from_name = None
    if m:
        hh, mm, ss, ms = m.groups()
        try:
            from_name = datetime(1900, 1, 1, int(hh), int(mm), int(ss),
                                 int((ms or "0").ljust(3, "0")) * 1000)
        except ValueError:
            from_name = None

    if header and from_name and header.time().replace(microsecond=0) == from_name.time().replace(microsecond=0):
        return header.replace(microsecond=from_name.microsecond), "header+filename"
    if header:
        return header, "header"
    if from_name:
        return from_name, "filename"
    return None, ""


def load_spectra(path) -> SpectrumSet:
    """
    Lê um arquivo de espectro óptico (intensidade por comprimento de onda).

    Aceita o formato largo (uma coluna de comprimento de onda e uma coluna de
    intensidade por traço) e o formato longo de analisadores de espectro, em
    que os traços vêm empilhados com uma coluna de rótulo (``CH 1``,
    ``Subset 2``…); traços sem dados são descartados. Também lê o binário do
    catman (:func:`read_catman_binary`).

    O arquivo é aberto uma vez só: numa pasta sincronizada ou vigiada pelo
    antivírus, abrir custa mais que ler, e uma evolução abre milhares deles.
    """
    raw = Path(path).read_bytes()
    if _is_catman(raw):
        return _load_catman_spectra(path, raw)
    df, fmt = read_table(path, raw=raw)
    spectra = _spectra_from_table(df, fmt, Path(path).name)
    spectra.metadata = read_preamble(path, fmt, raw)
    spectra.acquired, spectra.acquired_from = acquisition_time(path, spectra.metadata)
    if "transmission" in Path(path).stem.lower():
        spectra.intensity_unit = "%"
    return spectra


# ─────────────────────────────────────────────────────────────────────────────
# catman binário (.BIN)
# ─────────────────────────────────────────────────────────────────────────────

# Os dois primeiros bytes de um binário do catman (HBM): 5010 a 5012,
# conforme a versão que gravou
CATMAN_FILE_IDS = (5010, 5011, 5012)
_CATMAN_RESERVED = 32                    # textos reservados depois do comentário
_OLE_EPOCH = datetime(1899, 12, 30)     # as datas do catman contam dias a partir daqui
# Nome do canal que é o eixo de um espectro ("Wavelength CH1" no FS22)
_WAVELENGTH_NAMES = ("wavelength", "comprimento de onda", "lambda", "λ")
_UNIT_NAMES = {"db": "dB", "dbm": "dBm"}


@dataclass
class CatmanChannel:
    """Um canal do binário do catman: valores, unidade e quando foi gravado."""

    name: str
    unit: str
    values: np.ndarray
    recorded: Optional[datetime] = None


def _is_catman(head: bytes) -> bool:
    return len(head) >= 2 and struct.unpack("<h", head[:2])[0] in CATMAN_FILE_IDS


def is_catman_binary(path) -> bool:
    """O arquivo começa com o identificador de um binário do catman?"""
    with open(path, "rb") as f:
        return _is_catman(f.read(2))


def _ole_date(dias: float) -> Optional[datetime]:
    if not np.isfinite(dias) or dias <= 0:
        return None
    return _OLE_EPOCH + timedelta(milliseconds=round(dias * 86_400_000))


def read_catman_binary(path, raw: Optional[bytes] = None) -> Tuple[List[CatmanChannel], int]:
    """
    Lê os canais de um binário do catman (HBM); devolve ``(canais, versão)``.

    O cabeçalho diz onde começam os dados, traz um comentário e 32 textos
    reservados, e aponta o cabeçalho de cada canal: número de valores, nome,
    unidade, comentário, formato, bytes por valor e a data da gravação. Os
    valores vêm depois, um canal após o outro. O resto do cabeçalho de cada
    canal (escala, sensor, fórmula) não muda os valores gravados.
    """
    raw = Path(path).read_bytes() if raw is None else raw
    nome = Path(path).name
    pos = 0

    def take(fmt):
        nonlocal pos
        valor = struct.unpack_from(fmt, raw, pos)
        pos += struct.calcsize(fmt)
        return valor[0] if len(valor) == 1 else valor

    def text():
        nonlocal pos
        n = take("<h")
        if n < 0 or pos + n > len(raw):
            raise struct.error
        valor = raw[pos:pos + n].decode("cp1252", errors="replace")
        pos += n
        return valor.replace("\x00", "").strip()

    try:
        versao, inicio = take("<h"), take("<i")
        text()                                          # comentário do arquivo
        for _ in range(_CATMAN_RESERVED):
            text()
        n_canais = take("<h")
        take("<i")                                      # maior número de valores
        cabecalhos = [take("<i") for _ in range(max(n_canais, 0))]
        if not (0 < n_canais and 0 < inicio <= len(raw)):
            raise struct.error

        canais, tamanhos = [], []
        for onde in cabecalhos:
            if not 0 <= onde < len(raw):
                raise struct.error
            pos = onde
            n, canal, unidade = take("<i"), text(), text()
            text()                                      # comentário do canal
            formato, largura, dias = take("<h"), take("<h"), take("<d")
            if formato != 0 or largura not in (4, 8):
                raise ValueError(tr("reader.catmanChannelFormat", name=nome, channel=canal))
            canais.append(CatmanChannel(canal, unidade, np.empty(0), _ole_date(dias)))
            tamanhos.append((n, largura))
    except struct.error:
        raise ValueError(tr("reader.catmanBroken", name=nome)) from None

    pos = inicio
    for canal, (n, largura) in zip(canais, tamanhos):
        if n < 0 or pos + n * largura > len(raw):
            raise ValueError(tr("reader.catmanBroken", name=nome))
        canal.values = np.frombuffer(raw, f"<f{largura}", n, pos).astype(float)
        pos += n * largura
    return canais, versao


def _is_axis(channel: CatmanChannel) -> bool:
    return channel.name.lower().startswith(_WAVELENGTH_NAMES)


def _catman_pairs(channels: List[CatmanChannel]) -> List[Tuple[CatmanChannel, CatmanChannel]]:
    """
    ``(eixo, traço)`` de cada espectro. O eixo é o canal de comprimento de
    onda ("Wavelength CH1"); cada traço usa o eixo com o mesmo final de nome
    ("Spectrum CH1") ou, não havendo, o único eixo com o mesmo número de pontos.
    """
    eixos = [c for c in channels if _is_axis(c)] or [c for c in channels if _is_wavelength(c.values)]
    pares = []
    for canal in channels:
        if canal in eixos:
            continue
        mesmos = [e for e in eixos if len(e.values) == len(canal.values)]
        final = canal.name.split()[-1].lower() if canal.name.split() else ""
        eixo = next((e for e in mesmos if e.name.split() and e.name.split()[-1].lower() == final), None)
        if eixo is None and len(mesmos) == 1:
            eixo = mesmos[0]
        if eixo is not None:
            pares.append((eixo, canal))
    return pares


def _classify_catman(channels: List[CatmanChannel]) -> str:
    return "spectrum" if _catman_pairs(channels) else "timeseries"


def _load_catman_spectra(path, raw: Optional[bytes] = None) -> SpectrumSet:
    channels, _ = read_catman_binary(path, raw)
    lidos = [(s, traco) for eixo, traco in _catman_pairs(channels)
             if (s := _make_spectrum(traco.name, eixo.values, traco.values))]
    if not lidos:
        raise ValueError(tr("reader.noSpectrumTrace"))
    traco = lidos[0][1]
    resultado = SpectrumSet(spectra=[s for s, _ in lidos], source=Path(path).name,
                            intensity_unit=_UNIT_NAMES.get(traco.unit.lower(), traco.unit) or "a.u.")
    if traco.recorded:
        resultado.metadata = {"Date": traco.recorded.isoformat(timespec="milliseconds")}
    resultado.acquired, resultado.acquired_from = acquisition_time(path, resultado.metadata)
    return resultado


def _describe_catman(path) -> dict:
    channels, versao = read_catman_binary(path)
    info = {
        "kind": _classify_catman(channels),
        "format": tr("reader.catmanFormat", version=versao),
        "encoding": "binary",
        "columns": [f"{c.name} [{c.unit}]" if c.unit else c.name for c in channels],
        "n_rows": max(len(c.values) for c in channels),
    }
    if info["kind"] == "spectrum":
        spectra = _load_catman_spectra(path)
        first = spectra.spectra[0]
        info.update(traces=spectra.names, n_points=first.n_points,
                    wavelength_range=[round(float(first.wavelength[0]), 3),
                                      round(float(first.wavelength[-1]), 3)])
    else:
        info["channels"] = [c.name for c in channels]
    return info


# ─────────────────────────────────────────────────────────────────────────────

# Arquivos que descrevem o ensaio, sem conter os dados (catman)
DESCRIPTOR_EXTENSIONS = {".tsx", ".tsm"}


def read_descriptor(text: str) -> dict:
    """
    Lê um descritor do catman (linhas ``CHAVE=valor``) e devolve o que
    interessa: o arquivo de dados que ele acompanha, a taxa de amostragem,
    o número de amostras e o instante de início.
    """
    info = {}
    for line in text.splitlines():
        if "=" in line:
            key, _, value = line.partition("=")
            info[key.strip()] = value.strip()
    return {
        "data_file": info.get("Data file") or info.get("DATAFILE", "").split("\\")[-1],
        "sample_rate": info.get("Default sample rate"),
        "n_samples": info.get("Number of samples default sample rate"),
        "start_time": info.get("Start time"),
        "stop_time": info.get("Stop time"),
    }


def file_fingerprint(path) -> dict:
    """Nome, tamanho, data de modificação e SHA-256 do arquivo de origem."""
    path = Path(path)
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    stat = path.stat()
    return {
        "file": path.name,
        "size_bytes": stat.st_size,
        "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
        "sha256": digest.hexdigest(),
    }

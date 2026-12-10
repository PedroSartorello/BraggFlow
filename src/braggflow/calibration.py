"""
Sensor calibration: a curve fitted to (x, y) pairs the user pastes in.

x is the reference value (refractive index, temperature, concentration…) and
y the sensor's response (λ, Δλ…). The Calibration tab of the web app pastes
the pairs as text, so :func:`parse_pasted_table` reads what spreadsheets put
on the clipboard, and :func:`fit_polynomial` fits

    y = a₀ + a₁·x + … + a_d·x^d

by ordinary least squares, with the standard error of each coefficient and
the coefficient of determination R². For a line (d = 1), a₁ is the
sensitivity in units of y per unit of x.

Ordinary least squares treats x as exact and gives every point the same
weight (see Cox, Forbes & Harris, *The classification and solution of
regression problems for calibration*, NPL Report CMSC 24/03, 2004, for the
cases where that does not hold).
"""

import math
import re
from typing import List, Optional, Sequence

import numpy as np

from .i18n import tr
from .options import resolve_section

MAX_DEGREE = 3

# What the Calibration tab keeps in the project: the pasted text as it is,
# the degree of the polynomial and the names and units of the two axes
CALIBRATION_SPEC = {
    "text": ("str", "", None, "Dados"),
    "degree": ("int", 1, (1, MAX_DEGREE), "Grau do polinômio"),
    "x_label": ("str", "", None, "Nome de x"),
    "x_unit": ("str", "", None, "Unidade de x"),
    "y_label": ("str", "", None, "Nome de y"),
    "y_unit": ("str", "", None, "Unidade de y"),
}


def resolve_calibration_options(user: Optional[dict] = None) -> dict:
    """Validates the Calibration tab options and fills in the defaults."""
    return resolve_section(CALIBRATION_SPEC, user)


# ── Pasted data ──────────────────────────────────────────────────────────────

_NUMBER = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
_COMMA_DECIMAL = re.compile(r"[-+]?\d*,\d+(?:[eE][-+]?\d+)?")


def _number(field: str, decimal: str) -> float:
    """
    A cell as a number, or NaN. With a decimal comma, a dot in the cell makes
    it unreadable (``1.550,2`` may be 1550.2 or a typo), and the other way
    round: thousands separators are never guessed.
    """
    texto = field.strip()
    other = "." if decimal == "," else ","
    if other in texto:
        return math.nan
    texto = texto.replace(",", ".")
    return float(texto) if _NUMBER.fullmatch(texto) else math.nan


def parse_pasted_table(text: str) -> dict:
    """
    Reads (x, y) pairs from pasted text: the first column is x, the second y.

    * Columns are split by tabs (spreadsheets), else by semicolons, else by
      spaces; a text with none of those and commas between numbers is read
      as comma-separated values with a decimal point.
    * The decimal mark is the comma when any cell is a number written with a
      comma (as Portuguese spreadsheets copy them), else the point.
    * A first line without numbers is the header (``header``: its cells).
    * Blank lines are skipped. A line whose x or y is not a number stays,
      with NaN, so the page can show which lines were left out.

    Returns ``rows`` (``line`` counted from 1, ``text``, ``x``, ``y``),
    ``header``, ``decimal`` and ``columns`` (the most cells in a data line).
    """
    linhas = [(i + 1, linha.rstrip("\r\n")) for i, linha in enumerate(str(text or "").splitlines())
              if linha.strip()]
    if not linhas:
        return {"rows": [], "header": None, "decimal": ".", "columns": 0}

    if any("\t" in linha for _, linha in linhas):
        sep = "\t"
    elif any(";" in linha for _, linha in linhas):
        sep = ";"
    elif all(len(linha.split()) == 1 for _, linha in linhas) and any("," in linha for _, linha in linhas):
        sep = ","
    else:
        sep = None                      # runs of spaces
    celulas = [(n, linha, [c.strip() for c in linha.split(sep)]) for n, linha in linhas]

    decimal = "," if sep != "," and any(
        _COMMA_DECIMAL.fullmatch(c) for _, _, cs in celulas for c in cs) else "."

    header = None
    primeira = celulas[0][2]
    if all(math.isnan(_number(c, decimal)) for c in primeira):
        header = primeira
        celulas = celulas[1:]

    rows = []
    for n, linha, cs in celulas:
        x = _number(cs[0], decimal) if len(cs) > 0 else math.nan
        y = _number(cs[1], decimal) if len(cs) > 1 else math.nan
        rows.append({"line": n, "text": linha, "x": x, "y": y})
    return {"rows": rows, "header": header, "decimal": decimal,
            "columns": max((len(cs) for _, _, cs in celulas), default=0)}


# ── Fit ──────────────────────────────────────────────────────────────────────

def _to_original_basis(degree: int, centre: float, scale: float) -> np.ndarray:
    """
    Matrix T with a = T·g, from the coefficients g of the polynomial in
    u = (x − c)/s to those of the same polynomial in x:
    aₖ = Σⱼ gⱼ·C(j, k)·(−c)^(j−k) / s^j, for k ≤ j.
    """
    p = degree + 1
    T = np.zeros((p, p))
    for j in range(p):
        for k in range(j + 1):
            T[k, j] = math.comb(j, k) * (-centre) ** (j - k) / scale ** j
    return T


def fit_polynomial(x: Sequence[float], y: Sequence[float], degree: int = 1) -> dict:
    """
    Least-squares polynomial ``y = a₀ + a₁·x + … + a_d·x^d`` through the
    points where both x and y are finite; the others are counted in
    ``n_missing``.

    The fit is solved in the centred, scaled variable u = (x − x̄)/h, with h
    half the range of x, and the coefficients are then written in x. In x
    itself the normal equations are badly conditioned when the data sit far
    from zero (a refractive index near 1.33, a wavelength near 1550 nm).

    Returns, besides ``coefficients`` (``power``, ``value``, ``stderr``):

    * ``r2`` = 1 − SS_res/SS_tot (None when every y is equal);
    * ``r2_adjusted`` = 1 − (SS_res/ν)/(SS_tot/(n − 1)), with ν = n − d − 1;
    * ``residual_std`` = √(SS_res/ν), the scatter of the points around the
      curve, which the standard errors use: Cov(a) = s²·(VᵀV)⁻¹;
    * ``fitted`` and ``residuals`` for every input point (NaN where x, or
      for the residual y, is missing).

    With ν = 0 (as many points as coefficients) the curve passes through
    every point and there is no uncertainty: standard errors are None.
    """
    if not isinstance(degree, (int, np.integer)) or not 1 <= degree <= MAX_DEGREE:
        raise ValueError(tr("calib.degree", degree=degree, max=MAX_DEGREE))
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    if x.shape != y.shape or x.ndim != 1:
        raise ValueError(tr("calib.lengths"))

    validos = np.isfinite(x) & np.isfinite(y)
    xs, ys = x[validos], y[validos]
    n, p = int(validos.sum()), degree + 1
    if n < p:
        raise ValueError(tr("calib.tooFew", n=n, needed=p, degree=degree))
    if len(np.unique(xs)) < p:
        raise ValueError(tr("calib.distinctX", needed=p, degree=degree))

    centro = float(np.mean(xs))
    escala = float(np.ptp(xs)) / 2.0
    V = np.vander((xs - centro) / escala, p, increasing=True)
    g, *_ = np.linalg.lstsq(V, ys, rcond=None)

    residuos = ys - V @ g
    ss_res = float(residuos @ residuos)
    ss_tot = float(np.sum((ys - np.mean(ys)) ** 2))
    dof = n - p
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else None
    r2_adj = (1.0 - (ss_res / dof) / (ss_tot / (n - 1))) if dof > 0 and ss_tot > 0 else None

    T = _to_original_basis(degree, centro, escala)
    a = T @ g
    if dof > 0:
        s2 = ss_res / dof
        cov_a = T @ (s2 * np.linalg.inv(V.T @ V)) @ T.T
        erros: List[Optional[float]] = [float(np.sqrt(max(v, 0.0))) for v in np.diag(cov_a)]
    else:
        s2 = None
        erros = [None] * p

    fit = {
        "degree": int(degree),
        "coefficients": [{"power": k, "value": float(a[k]), "stderr": erros[k]} for k in range(p)],
        "r2": r2,
        "r2_adjusted": r2_adj,
        "residual_std": float(np.sqrt(s2)) if s2 is not None else None,
        "n": n,
        "n_missing": int(len(x) - n),
        "dof": dof,
        "x_min": float(np.min(xs)),
        "x_max": float(np.max(xs)),
        # The curve in u, for evaluating it without the cancellation of the
        # coefficients written in x
        "centre": centro,
        "scale": escala,
        "centred_coefficients": [float(v) for v in g],
    }
    fit["fitted"] = fit_curve(fit, x)
    fit["residuals"] = np.where(validos, y - fit["fitted"], np.nan)
    return fit


def fit_curve(fit: dict, x: Sequence[float]) -> np.ndarray:
    """Values of the fitted curve at ``x`` (NaN where x is NaN)."""
    u = (np.asarray(x, dtype=float) - fit["centre"]) / fit["scale"]
    return np.polynomial.polynomial.polyval(u, fit["centred_coefficients"])

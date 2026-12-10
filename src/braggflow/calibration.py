"""
Sensor calibration: a curve fitted to rows of (reference x, measured y).

x is the reference value typed by the user (refractive index, temperature,
concentration…). y comes from a stretch the user selected in the Séries
temporais or Espectros tab and sent here: the server already measured that
stretch (``analysis.selection_statistics``), and the row keeps, for every
channel or track, the mean, standard deviation and number of samples.
:func:`calibration_data` takes the chosen curve from every row, subtracts
the baseline row when one is marked, and :func:`fit_polynomial` fits

    y = a₀ + a₁·x + … + a_d·x^d

to the means by ordinary least squares, with the standard error of each
coefficient and the coefficient of determination R². For a line (d = 1),
a₁ is the sensitivity in units of y per unit of x.

Ordinary least squares treats x as exact and gives every row the same
weight (see Cox, Forbes & Harris, *The classification and solution of
regression problems for calibration*, NPL Report CMSC 24/03, 2004, for the
cases where that does not hold).
"""

import math
from typing import List, Optional, Sequence

import numpy as np

from .i18n import tr
from .options import resolve_section

MAX_DEGREE = 3
POINT_SOURCES = ("series", "spectra", "manual")

# What the Calibration tab keeps in the project, besides its rows
CALIBRATION_SPEC = {
    "degree": ("int", 1, (1, MAX_DEGREE), "Grau do polinômio"),
    "curve": ("str", "", None, "Curva"),
    "baseline": ("int?", None, (0, None), "Linha de base"),
    "x_label": ("str", "", None, "Nome de x"),
    "x_unit": ("str", "", None, "Unidade de x"),
    "y_label": ("str", "", None, "Nome de y"),
}

# One row: the typed reference and the measured stretch it came from
POINT_SPEC = {
    "x": ("float?", None, None, "Valor de referência"),
    "source": ("choice", "manual", POINT_SOURCES, "Origem"),
    "label": ("str", "", None, "Descrição"),
    "file": ("str", "", None, "Arquivo"),
    "start": ("float?", None, None, "Início do trecho"),
    "end": ("float?", None, None, "Fim do trecho"),
    "axis": ("str", "", None, "Eixo do trecho"),
    "quantity": ("str", "", None, "Grandeza"),
    "unit": ("str", "", None, "Unidade"),
    "relative": ("bool", False, None, "Relativo ao início"),
    "manual_y": ("float?", None, None, "Valor de y"),
}

CURVE_SPEC = {
    "key": ("str", "", None, "Curva"),
    "name": ("str", "", None, "Nome da curva"),
    "mean": ("float?", None, None, "Média"),
    "std": ("float?", None, (0.0, None), "Desvio padrão"),
    "n": ("int?", None, (0, None), "Amostras"),
}


def resolve_calibration_options(user: Optional[dict] = None) -> dict:
    """
    Validates the Calibration tab options and fills in the defaults. Rows
    keep only known fields; a baseline past the last row is dropped.
    """
    user = user or {}
    opts = resolve_section(CALIBRATION_SPEC, user)
    pontos = user.get("points") or []
    if not isinstance(pontos, list):
        raise ValueError(tr("calib.invalidRows"))
    opts["points"] = []
    for i, ponto in enumerate(pontos):
        prefixo = tr("calib.rowPrefix", n=i + 1)
        limpo = resolve_section(POINT_SPEC, ponto, prefix=prefixo)
        curvas = ponto.get("curves") or []
        if not isinstance(curvas, list):
            raise ValueError(tr("calib.invalidRows"))
        limpo["curves"] = [resolve_section(CURVE_SPEC, c, prefix=prefixo) for c in curvas]
        opts["points"].append(limpo)
    if opts["baseline"] is not None and opts["baseline"] >= len(opts["points"]):
        opts["baseline"] = None
    return opts


def calibration_data(points: Sequence[dict], curve: str = "", baseline: Optional[int] = None) -> dict:
    """
    The values to fit, one per row: x is the typed reference and y the mean
    of the chosen ``curve`` (a channel or track ``key``) in that row, or the
    value typed by hand in a ``manual`` row. Without a ``curve``, the first
    one found is used.

    With ``baseline`` (a row index), that row's y is subtracted from every
    row, so the baseline row becomes 0 and y is the change from it (Δλ).
    This shifts the curve without changing its shape: the sensitivity (the
    slope) and R² are the same with or without it. The standard deviation
    of each row is its own; the baseline's is not added to it.

    A row without x or without the curve stays, as NaN, with its reason in
    ``reasons`` (``"no_x"``, ``"no_curve"``). Rows in different units are an
    error, as is a baseline row without the curve.
    """
    curvas, vistas = [], set()
    for ponto in points:
        for c in ponto.get("curves") or []:
            if c["key"] not in vistas:
                vistas.add(c["key"])
                curvas.append({"key": c["key"], "name": c.get("name") or c["key"]})
    if not curve or curve not in vistas:
        curve = curvas[0]["key"] if curvas else ""

    x, y, std, n, unidades, motivos = [], [], [], [], [], []
    for ponto in points:
        if ponto.get("source") == "manual":
            valor = {"mean": ponto.get("manual_y"), "std": None, "n": None}
        else:
            valor = next((c for c in ponto.get("curves") or [] if c["key"] == curve), None)
            if valor is not None and ponto.get("unit"):
                unidades.append(ponto["unit"])
        media = None if valor is None else valor.get("mean")
        x.append(np.nan if ponto.get("x") is None else float(ponto["x"]))
        y.append(np.nan if media is None else float(media))
        std.append(np.nan if valor is None or valor.get("std") is None else float(valor["std"]))
        n.append(None if valor is None else valor.get("n"))
        motivos.append("no_x" if ponto.get("x") is None else "no_curve" if media is None else None)

    if len(set(unidades)) > 1:
        raise ValueError(tr("calib.mixedUnits", units=", ".join(sorted(set(unidades)))))
    y_bruto = np.array(y, dtype=float)
    base = None
    if baseline is not None:
        base = y_bruto[baseline]
        if not np.isfinite(base):
            raise ValueError(tr("calib.baselineEmpty", n=baseline + 1))
    return {
        "x": np.array(x, dtype=float),
        "y": y_bruto - base if base is not None else y_bruto.copy(),
        "y_raw": y_bruto,
        "std": np.array(std, dtype=float),
        "n": n,
        "reasons": motivos,
        "curve": curve,
        "curves": curvas,
        "unit": unidades[0] if unidades else "",
        "baseline_value": float(base) if base is not None else None,
    }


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

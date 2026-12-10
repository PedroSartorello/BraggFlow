"""
Calibration tab: reading pasted (x, y) data and fitting a polynomial.

Every expected value below comes from a hand calculation or from data built
on an exact polynomial, never from the code's own output.
"""

import math

import numpy as np
import pytest

from braggflow.calibration import (
    fit_curve,
    fit_polynomial,
    parse_pasted_table,
    resolve_calibration_options,
)


# ── Pasted data ──────────────────────────────────────────────────────────────

def _xy(table):
    return [(r["x"], r["y"]) for r in table["rows"]]


def test_spreadsheet_paste_with_decimal_comma():
    # What a Portuguese spreadsheet puts on the clipboard: tabs and decimal commas
    table = parse_pasted_table("1,333\t1550,2\n1,350\t1551,4\n")
    assert table["decimal"] == ","
    assert table["header"] is None
    assert _xy(table) == [(1.333, 1550.2), (1.35, 1551.4)]
    assert [r["line"] for r in table["rows"]] == [1, 2]


def test_header_line_gives_the_column_names():
    table = parse_pasted_table("n [RIU];λ [nm]\n1,333;1550,2\n1,340;1550,9")
    assert table["header"] == ["n [RIU]", "λ [nm]"]
    assert _xy(table) == [(1.333, 1550.2), (1.34, 1550.9)]
    assert [r["line"] for r in table["rows"]] == [2, 3]


def test_space_separated_with_decimal_point():
    table = parse_pasted_table("1.333   1550.2\n  1.35 1551.4  \n\n")
    assert table["decimal"] == "."
    assert _xy(table) == [(1.333, 1550.2), (1.35, 1551.4)]


def test_comma_separated_values_with_decimal_point():
    table = parse_pasted_table("1.333,1550.2\n1.35,1551.4")
    assert table["decimal"] == "."
    assert _xy(table) == [(1.333, 1550.2), (1.35, 1551.4)]


def test_scientific_notation():
    table = parse_pasted_table("1e-3\t2,5E+2")
    assert _xy(table) == [(0.001, 250.0)]


def test_unreadable_cells_stay_as_missing_rows():
    # A row that is not a number is kept (NaN) so the page can show it
    table = parse_pasted_table("1,333\t1550,2\n1,340\tabc\n1,350\t1551,4")
    assert len(table["rows"]) == 3
    assert math.isnan(table["rows"][1]["y"])
    assert table["rows"][1]["x"] == 1.34
    assert table["rows"][1]["text"] == "1,340\tabc"


def test_thousands_separators_are_not_guessed():
    # "1.550,2" could be 1550.2 or a typo: it is left out, not guessed
    table = parse_pasted_table("1,333\t1.550,2")
    assert math.isnan(table["rows"][0]["y"])


def test_single_column_rows_have_no_y():
    table = parse_pasted_table("1,333\t1550,2\n1,340")
    assert math.isnan(table["rows"][1]["y"])


def test_extra_columns_are_counted_and_ignored():
    table = parse_pasted_table("1\t2\t99\n2\t4\t98")
    assert table["columns"] == 3
    assert _xy(table) == [(1.0, 2.0), (2.0, 4.0)]


def test_empty_paste():
    table = parse_pasted_table("  \n\n")
    assert table["rows"] == [] and table["header"] is None


# ── Fit ──────────────────────────────────────────────────────────────────────

def test_linear_fit_against_hand_calculation():
    # x = 0..3, y = 1, 3, 2, 5. By hand:
    #   x̄ = 1.5, ȳ = 2.75, Sxx = 5, Sxy = 5.5, Syy = 8.75
    #   slope = Sxy/Sxx = 1.1; intercept = ȳ − slope·x̄ = 1.1
    #   SS_res = Syy − slope·Sxy = 2.7; s² = 2.7/2 = 1.35
    #   R² = 1 − 2.7/8.75; R²_adj = 1 − (2.7/8.75)·3/2
    #   u(slope) = √(s²/Sxx) = √0.27; u(intercept) = √(s²(1/n + x̄²/Sxx)) = √0.945
    fit = fit_polynomial([0, 1, 2, 3], [1, 3, 2, 5], degree=1)
    values = [c["value"] for c in fit["coefficients"]]
    errors = [c["stderr"] for c in fit["coefficients"]]
    assert [c["power"] for c in fit["coefficients"]] == [0, 1]
    np.testing.assert_allclose(values, [1.1, 1.1], rtol=1e-12)
    np.testing.assert_allclose(errors, [math.sqrt(0.945), math.sqrt(0.27)], rtol=1e-12)
    np.testing.assert_allclose(fit["r2"], 1 - 2.7 / 8.75, rtol=1e-12)
    np.testing.assert_allclose(fit["r2_adjusted"], 1 - (2.7 / 8.75) * 3 / 2, rtol=1e-12)
    np.testing.assert_allclose(fit["residual_std"], math.sqrt(1.35), rtol=1e-12)
    assert fit["n"] == 4 and fit["dof"] == 2
    np.testing.assert_allclose(fit["fitted"], [1.1, 2.2, 3.3, 4.4], rtol=1e-12)
    np.testing.assert_allclose(fit["residuals"], [-0.1, 0.8, -1.3, 0.6], atol=1e-12)


def test_line_far_from_the_origin_keeps_its_precision():
    # An LMR-like calibration: refractive index near 1.33 against λ near 1550 nm,
    # on an exact line of 6715 nm/RIU. Without centring, the normal equations
    # lose digits here.
    x = np.array([1.333, 1.345, 1.360, 1.381, 1.402, 1.420])
    y = 1550.0 + 6715.0 * (x - 1.333)
    fit = fit_polynomial(x, y, degree=1)
    intercept, slope = (c["value"] for c in fit["coefficients"])
    np.testing.assert_allclose(slope, 6715.0, rtol=1e-10)
    np.testing.assert_allclose(intercept, 1550.0 - 6715.0 * 1.333, rtol=1e-10)
    np.testing.assert_allclose(fit["r2"], 1.0, rtol=0, atol=1e-12)


def test_quadratic_recovers_an_exact_parabola():
    x = np.arange(5.0)
    y = 2.0 - x + 0.5 * x**2
    fit = fit_polynomial(x, y, degree=2)
    np.testing.assert_allclose([c["value"] for c in fit["coefficients"]], [2.0, -1.0, 0.5],
                               rtol=0, atol=1e-12)
    np.testing.assert_allclose(fit["r2"], 1.0, rtol=0, atol=1e-12)


def test_cubic_recovers_an_exact_cubic_near_lmr_values():
    # Curved LMR-like response; the coefficients in the original x are
    # ill-conditioned by nature, so the check is on the curve itself
    x = np.linspace(1.333, 1.42, 8)
    y = 1500.0 + 4000.0 * (x - 1.333) + 3.0e4 * (x - 1.333) ** 2 + 2.0e5 * (x - 1.333) ** 3
    fit = fit_polynomial(x, y, degree=3)
    np.testing.assert_allclose(fit["fitted"], y, rtol=1e-11)
    np.testing.assert_allclose(fit_curve(fit, [1.35, 1.4]),
                               1500.0 + 4000.0 * np.array([0.017, 0.067])
                               + 3.0e4 * np.array([0.017, 0.067]) ** 2
                               + 2.0e5 * np.array([0.017, 0.067]) ** 3, rtol=1e-11)


def test_exact_fit_has_no_uncertainty():
    # As many points as coefficients: no degrees of freedom left
    fit = fit_polynomial([0, 1, 2], [1, 0, 3], degree=2)
    assert fit["dof"] == 0
    assert all(c["stderr"] is None for c in fit["coefficients"])
    assert fit["r2_adjusted"] is None and fit["residual_std"] is None
    np.testing.assert_allclose(fit["r2"], 1.0, rtol=0, atol=1e-12)


def test_missing_points_are_left_out_and_counted():
    fit = fit_polynomial([0, 1, np.nan, 2, 3, 4], [1, 3, 7, 2, np.nan, 5], degree=1)
    # Valid points (0,1) (1,3) (2,2) (4,5), by hand:
    # x̄ = 1.75, ȳ = 2.75, Sxx = 8.75, Sxy = 7.75, slope = 7.75/8.75.
    # A row with x but no y still gets the curve's value, not a residual.
    assert fit["n"] == 4 and fit["n_missing"] == 2
    np.testing.assert_allclose(fit["coefficients"][1]["value"], 7.75 / 8.75, rtol=1e-12)
    assert math.isnan(fit["fitted"][2]) and math.isnan(fit["residuals"][4])
    np.testing.assert_allclose(fit["fitted"][0], 2.75 - 7.75 / 8.75 * 1.75, rtol=1e-12)
    np.testing.assert_allclose(fit["fitted"][4], 2.75 + 7.75 / 8.75 * (3 - 1.75), rtol=1e-12)


def test_too_few_points():
    with pytest.raises(ValueError):
        fit_polynomial([1, 2], [3, 4], degree=2)


def test_needs_distinct_x_values():
    with pytest.raises(ValueError):
        fit_polynomial([1, 1, 1, 2], [3, 4, 5, 6], degree=2)


def test_constant_y_has_no_r2():
    # R² = 1 − SS_res/SS_tot is undefined when every y is the same
    fit = fit_polynomial([0, 1, 2, 3], [5, 5, 5, 5], degree=1)
    assert fit["r2"] is None
    np.testing.assert_allclose(fit["coefficients"][1]["value"], 0.0, atol=1e-12)


def test_degree_out_of_range():
    with pytest.raises(ValueError):
        fit_polynomial([0, 1, 2, 3, 4], [0, 1, 2, 3, 4], degree=0)


# ── Options saved in the project ─────────────────────────────────────────────

def test_options_defaults_and_validation():
    opts = resolve_calibration_options({})
    assert opts["degree"] == 1 and opts["text"] == ""
    assert resolve_calibration_options({"degree": "2", "x_unit": "RIU"})["degree"] == 2
    with pytest.raises(ValueError):
        resolve_calibration_options({"degree": "7"})

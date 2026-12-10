"""
Calibration tab: rows of (reference x, measured set y) and the polynomial fit.

Every expected value below comes from a hand calculation or from data built
on an exact polynomial, never from the code's own output.
"""

import math

import numpy as np
import pytest

from braggflow.calibration import (
    calibration_data,
    fit_curve,
    fit_polynomial,
    resolve_calibration_options,
)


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


# ── Rows: a reference x and a set of y sent from a tab ───────────────────────

def _row(x, means, unit="nm", source="spectra", **extra):
    """A row as the page sends it: one entry per curve (track or channel)."""
    return {"x": x, "source": source, "unit": unit, "start": 0, "end": 1,
            "curves": [{"key": k, "name": k, "mean": m, "std": 0.01, "n": 20}
                       for k, m in means.items()], **extra}


def _lmr_rows():
    # x by hand: x̄ = 1.343, Sxx = 2·0.01² = 2e-4
    return [_row(1.333, {"vale": 1550.0, "pico": 1600.0}),
            _row(1.343, {"vale": 1552.0, "pico": 1601.0}),
            _row(1.353, {"vale": 1555.0, "pico": 1603.0})]


def test_the_baseline_row_is_subtracted_from_every_row():
    data = calibration_data(_lmr_rows(), curve="vale", baseline=0)
    np.testing.assert_array_equal(data["x"], [1.333, 1.343, 1.353])
    np.testing.assert_allclose(data["y"], [0.0, 2.0, 5.0], rtol=0, atol=1e-12)
    np.testing.assert_array_equal(data["y_raw"], [1550.0, 1552.0, 1555.0])
    assert data["baseline_value"] == 1550.0
    assert data["unit"] == "nm" and data["curve"] == "vale"


def test_baseline_moves_the_intercept_not_the_sensitivity():
    # y = 0, 2, 5 by hand: ȳ = 7/3, Sxy = 0.01·(7/3) + 0.01·(5 − 7/3) = 0.05,
    # slope = Sxy/Sxx = 250 nm/RIU; the absolute fit only adds 1550 to a₀
    rel = fit_polynomial(**_xy(calibration_data(_lmr_rows(), curve="vale", baseline=0)))
    absolute = fit_polynomial(**_xy(calibration_data(_lmr_rows(), curve="vale", baseline=None)))
    np.testing.assert_allclose(rel["coefficients"][1]["value"], 250.0, rtol=1e-12)
    np.testing.assert_allclose(absolute["coefficients"][1]["value"], 250.0, rtol=1e-12)
    np.testing.assert_allclose(absolute["coefficients"][0]["value"] - rel["coefficients"][0]["value"],
                               1550.0, rtol=1e-12)
    np.testing.assert_allclose(rel["r2"], absolute["r2"], rtol=1e-12)


def _xy(data):
    return {"x": data["x"], "y": data["y"], "degree": 1}


def test_another_baseline_row_and_another_curve():
    data = calibration_data(_lmr_rows(), curve="pico", baseline=2)
    np.testing.assert_allclose(data["y"], [-3.0, -2.0, 0.0], rtol=0, atol=1e-12)


def test_rows_without_x_or_without_the_curve_are_left_out_with_a_reason():
    rows = _lmr_rows() + [_row(None, {"vale": 1560.0}), _row(1.363, {"pico": 1604.0})]
    data = calibration_data(rows, curve="vale", baseline=0)
    assert np.isnan(data["y"][3]) or np.isnan(data["x"][3])
    assert np.isnan(data["y"][4])
    assert data["reasons"] == [None, None, None, "no_x", "no_curve"]
    assert data["std"][0] == 0.01 and data["n"][0] == 20


def test_a_row_typed_by_hand():
    rows = _lmr_rows() + [{"x": 1.363, "source": "manual", "manual_y": 1558.0, "curves": []}]
    data = calibration_data(rows, curve="vale", baseline=0)
    assert data["y"][3] == 8.0 and data["reasons"][3] is None
    assert np.isnan(data["std"][3])


def test_curves_are_listed_in_the_order_they_first_appear():
    rows = [_row(1, {"b": 1.0}), _row(2, {"a": 2.0, "b": 3.0})]
    assert [c["key"] for c in calibration_data(rows, curve="", baseline=None)["curves"]] == ["b", "a"]


def test_without_a_chosen_curve_the_first_is_used():
    assert calibration_data(_lmr_rows(), curve="", baseline=None)["curve"] == "vale"


def test_a_baseline_row_without_the_curve_is_an_error():
    rows = [_row(1.33, {"pico": 1.0})] + _lmr_rows()
    with pytest.raises(ValueError):
        calibration_data(rows, curve="vale", baseline=0)


def test_rows_in_different_units_are_not_mixed():
    rows = _lmr_rows()
    rows[1]["unit"] = "pm"
    with pytest.raises(ValueError):
        calibration_data(rows, curve="vale", baseline=0)


# ── Options saved in the project ─────────────────────────────────────────────

def test_options_defaults_and_validation():
    opts = resolve_calibration_options({})
    assert opts["degree"] == 1 and opts["points"] == [] and opts["baseline"] is None
    opts = resolve_calibration_options({"degree": "2", "x_unit": "RIU", "points": _lmr_rows(), "baseline": 1})
    assert opts["degree"] == 2 and opts["baseline"] == 1 and len(opts["points"]) == 3
    with pytest.raises(ValueError):
        resolve_calibration_options({"degree": "7"})


def test_typed_x_with_decimal_comma_and_empty_x():
    opts = resolve_calibration_options({"points": [_row("1,333", {"vale": 1550.0}), _row("", {"vale": 1.0})]})
    assert opts["points"][0]["x"] == 1.333 and opts["points"][1]["x"] is None


def test_a_baseline_past_the_last_row_is_dropped():
    assert resolve_calibration_options({"points": _lmr_rows(), "baseline": 5})["baseline"] is None


def test_unknown_point_fields_are_dropped():
    opts = resolve_calibration_options({"points": [{**_row(1, {"a": 1.0}), "evil": {"x": 1}}]})
    assert "evil" not in opts["points"][0]

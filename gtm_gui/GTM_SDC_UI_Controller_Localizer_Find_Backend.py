#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Created on Tue Aug 15 18:00:25 2023

@author: jasonpbu & hank

Backend of Find Trigger in the Localizer tab.

  - csv2df / slice_GTI: read and slice the decoder output (used by Preview Light Curve)
  - GRB trigger search, T50/T90 and T90 source/background counts (run_trigger)
  - decoder output -> per-detector arrays, Trigger UTC / attitude look-ups, output paths

The trigger algorithm is ported from better_trigger_localize/2.report_trigger_for_thesis_appendix.py
(version 2026/9/23). Every numerical step is kept identical to that script so the
results match it exactly; only the following were changed:
  - module-level script -> run_trigger() function, no hard-coded file names
  - ground-truth inputs (real_grb_info, satellite_attitude) removed
  - the Poisson threshold p-value and the main energy band are parameters
  - times are shifted by a time origin (floor of the earliest event to the
    bkg_bin_size grid); for data that starts within the first second the
    origin is 0 and nothing changes
  - plots can be drawn in a light (white background) or dark style

The algorithm part has no Qt dependency; progress and log messages go through callbacks.
For now the ADC column is taken as energy in keV (energy calibration will be
added before the Localizer later). Gain is ignored.
"""

### package ###
import os
import re
from datetime import datetime, timedelta
from itertools import product

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')  # off-screen rendering, safe to call from a worker thread
import matplotlib.pyplot as plt
plt.style.use('default')

from sklearn.preprocessing import StandardScaler
from sklearn.preprocessing import PolynomialFeatures
from sklearn.linear_model import LinearRegression
from sklearn.pipeline import make_pipeline

from scipy.stats import poisson
#====================

### function: read and slice the decoder output ###
def csv2df(csv):
    
    # Convert csv to data frame
    df = pd.read_csv(csv, sep=',')
    
    return df

def slice_GTI(df, t0, t1):
        
    # Flag good time interval, relative time from t0 to t1
    flags = (df['Relative Time'] >= t0) == (df['Relative Time'] <= t1)
    
    # Slice data frame
    sliced_df = df[flags]
    
    return sliced_df


#====================
### GRB trigger search ###
_trapezoid = getattr(np, 'trapezoid', None) or np.trapz  # np.trapz was renamed in NumPy 2

### fixed algorithm settings (same values as the research script) ###
BIN_SIZE_LIST = [0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10]  # s
TRIGGER_BACKWARD_TIME = 30  # s
TRIGGER_FORWARD_TIME = 30   # s
TRIGGER_FORWARD_GAP = 10    # s
BKG_BIN_SIZE = 1.0          # s
CUMULATIVE_BIN_SIZE = 0.001  # s
BKG_EXCLUDE_BACKWARD = 10   # s
BKG_EXCLUDE_FORWARD = 10    # s
ENERGY_BINS = np.array([50, 100, 150, 200, 250, 350, 500])  # keV
DEFAULT_MAIN_ENERGY_BAND = (50, 300)  # keV, [lo, hi)
DEFAULT_P_VALUE = 0.001
DEFAULT_DPI = 300
PLOT_STYLES = {'light': ('default', 'black'), 'dark': ('dark_background', 'white')}  # style, foreground
DEFAULT_PLOT_STYLE = 'light'

# Detector order used everywhere in this module
SENSOR_LIST = ['NN', 'NP', 'NT', 'NB', 'PN', 'PP', 'PT', 'PB', 'N', 'P']
SENSOR_NAMES = SENSOR_LIST[:8]

# Plot setup (research script)
PLOT_ORDER_LIST = [6, 7, 5, 4, 9,  # 'PT', 'PB', 'PP', 'PN', 'P'
                   2, 3, 1, 0, 8]  # 'NT', 'NB', 'NP', 'NN', 'N'
PLOT_AXS = list(product([0, 1], [0, 1, 2, 3, 4]))
PLOT_COLOR_LIST = ['#ff9999', '#ff9999', '#ff9999', '#ff9999', '#ff6666',
                   '#99ccff', '#99ccff', '#99ccff', '#99ccff', '#6699ff']


class TriggerError(RuntimeError):
    """Raised when no trigger can be found or a fit cannot be done."""


#====================
### functions copied from the research script ###
def fit_bkg(input_x, input_y, output_x):
    """Single 2nd-order polynomial background fit (kept for the trigger search)."""
    if len(input_x) == 0 or len(output_x) == 0:
        print(f"Warning: Empty array! input_x len={len(input_x)}, output_x len={len(output_x)}")
        return np.array([])

    scaler_x, scaler_y = StandardScaler(), StandardScaler()
    train_x = scaler_x.fit_transform(input_x[..., None])
    train_y = scaler_y.fit_transform(input_y[..., None])
    model = make_pipeline(PolynomialFeatures(2), LinearRegression())
    model.fit(train_x, train_y.ravel())
    Predictions = scaler_y.inverse_transform(
        model.predict(scaler_x.transform(output_x[..., None])).reshape(-1, 1)
    )
    return Predictions.flatten()


def fit_bkg_rate_model(input_x, input_y, bin_size):
    """
    Fit a 2nd-order polynomial to counts per `bin_size` bin and return a continuous
    background rate function r(t) [counts/s], clipped at 0. The function carries
    r(t) = c0 + c1*t + c2*t^2 (before clipping) in its `coef` attribute.
    """
    if len(input_x) < 3:
        raise TriggerError(f"Not enough bins to fit background: only {len(input_x)} available.")

    scaler_x, scaler_y = StandardScaler(), StandardScaler()
    train_x = scaler_x.fit_transform(np.asarray(input_x, dtype=float)[..., None])
    train_y = scaler_y.fit_transform(np.asarray(input_y, dtype=float)[..., None])
    model = make_pipeline(PolynomialFeatures(2), LinearRegression())
    model.fit(train_x, train_y.ravel())

    def rate_func(output_x):
        output_x = np.atleast_1d(np.asarray(output_x, dtype=float))
        counts_per_bin = scaler_y.inverse_transform(
            model.predict(scaler_x.transform(output_x[..., None])).reshape(-1, 1)
        ).flatten()
        return np.clip(counts_per_bin / bin_size, a_min=0.0, a_max=None)

    # Convert standardized coefficients back to the time axis
    lr = model.named_steps['linearregression']
    b0 = lr.intercept_ + lr.coef_[0]
    b1, b2 = lr.coef_[1], lr.coef_[2]
    mu_x, s_x = scaler_x.mean_[0], scaler_x.scale_[0]
    mu_y, s_y = scaler_y.mean_[0], scaler_y.scale_[0]
    k1, k2 = b1 / s_x, b2 / s_x**2
    c2 = s_y * k2
    c1 = s_y * (k1 - 2.0 * k2 * mu_x)
    c0 = mu_y + s_y * (b0 - k1 * mu_x + k2 * mu_x**2)
    rate_func.coef = np.array([c0, c1, c2]) / bin_size

    return rate_func


def sum_rate_models(rate_func_list):
    """Combine several detectors' background rate functions into one (for N / P sets)."""
    def rate_func(output_x):
        output_x = np.atleast_1d(np.asarray(output_x, dtype=float))
        return np.sum([f(output_x) for f in rate_func_list], axis=0)
    rate_func.coef = np.sum([f.coef for f in rate_func_list], axis=0)
    return rate_func


def integrate_rate(rate_func, t_lo, t_hi, n_sample=2001):
    """Integrate a background rate function over [t_lo, t_hi] -> expected background counts."""
    if t_hi <= t_lo:
        return 0.0
    ts = np.linspace(t_lo, t_hi, n_sample)
    return float(_trapezoid(rate_func(ts), ts))


def iterative_bkg_fit(x_full, hist_full, real_total_duration, bin_size, p_value=DEFAULT_P_VALUE,
                      label="", max_iter=50, verbose=True):
    """
    Iteratively fit background (used only by the trigger search):
    fit, drop bins above the Poisson threshold, refit, until no new bin is dropped.
    """
    mask = np.ones(len(hist_full), dtype=bool)
    background = None
    threshold = None
    for iteration in range(1, max_iter + 1):
        x_fit = x_full[mask]
        y_fit = hist_full[mask]
        if len(y_fit) < 3:
            print(f"[iterative_bkg_fit] {label}: WARNING - ran out of bins to fit at iteration "
                  f"{iteration}; using last valid background/mask.")
            break
        background = fit_bkg(x_fit, y_fit, x_full)

        threshold = poisson.ppf(1 - p_value/(real_total_duration/bin_size), background)
        exceed = hist_full > threshold
        new_mask = ~exceed
        n_excluded_this_iter = int(np.sum(mask & ~new_mask))
        n_excluded_total = int(np.sum(~new_mask))
        if verbose:
            print(f"[iterative_bkg_fit] {label} | iter {iteration}: "
                  f"newly excluded={n_excluded_this_iter}, "
                  f"total excluded so far={n_excluded_total} / {len(hist_full)} bins")
        if np.array_equal(new_mask, mask):
            if verbose:
                print(f"[iterative_bkg_fit] {label}: converged after {iteration} iteration(s), "
                      f"total excluded bins={n_excluded_total} / {len(hist_full)}")
            break
        mask = new_mask
    else:
        print(f"[iterative_bkg_fit] {label}: WARNING - reached max_iter={max_iter} without full convergence.")
    return background, threshold, mask


def find_crossing_time(cumsum, level, grid_origin, grid_bin, side='first', label="", log=print):
    """
    Time where the cumulative curve crosses `level` (right-hand edge of the crossing
    interval). side='first' -> earliest crossing (T75/T95), 'last' -> latest (T05/T25).
    """
    crossings = np.where(np.diff(np.sign(cumsum - level)))[0]
    if len(crossings) == 0:
        raise TriggerError(f"No crossing found for {label} (level={level:.3f}); "
                           f"cumulative curve range = [{np.min(cumsum):.3f}, {np.max(cumsum):.3f}].")
    idx = crossings[0] if side == 'first' else crossings[-1]
    t_cross = (idx + 1) * grid_bin + grid_origin
    log(f"[crossing] {label}: level={level:9.3f}, {len(crossings)} crossing(s), "
        f"taking the {side} one -> t={t_cross:.4f} s")
    return t_cross


#====================
### helpers ###
def time_origin(sensor_time, bkg_bin_size=BKG_BIN_SIZE):
    """Earliest event time, floored onto the bkg_bin_size grid."""
    t_min = min(np.min(t) for t in sensor_time if len(t) > 0)
    return float(np.floor(t_min / bkg_bin_size) * bkg_bin_size)


def energy_band_label(main_energy_band):
    lo, hi = main_energy_band
    return f'main{lo:g}-{hi:g}keV'


def _savefig(fig, path, dpi):
    fig.savefig(path, dpi=dpi)
    plt.close(fig)


#====================
### main entry ###
def run_trigger(sensor_time, sensor_energy, out_dir, file_tag,
                p_value=DEFAULT_P_VALUE, main_energy_band=DEFAULT_MAIN_ENERGY_BAND,
                utc_func=None, attitude_func=None,
                dpi=DEFAULT_DPI, make_plots=True, plot_style=DEFAULT_PLOT_STYLE,
                log=print, progress=None, is_cancelled=None):
    """
    Run the trigger search and report T50/T90 and source/background counts.

    Parameters
    ----------
    sensor_time, sensor_energy : list of 8 arrays
        Event times [s] and energies [keV] per detector, in SENSOR_NAMES order
        ('NN', 'NP', 'NT', 'NB', 'PN', 'PP', 'PT', 'PB').
    out_dir : str
        Folder for the CSV outputs and figures (created if missing).
    file_tag : str
        Prefix of every output file name.
    p_value : float
        Poisson threshold p-value (the research script uses 0.001).
    main_energy_band : (lo, hi)
        Main energy band [keV] used for the trigger search, unit selection and T90.
    utc_func : callable(abs_time) -> str, optional
        Converts an absolute event time (same time axis as sensor_time) to UTC.
    attitude_func : callable(abs_time) -> dict, optional
        Returns attitude/orbit columns (e.g. X, Y, Z, Q1..Q4) at an absolute time.
    log : callable(str)
        Receives log lines.
    progress : callable(step, total_steps, text), optional
        Progress callback.
    is_cancelled : callable() -> bool, optional
        Checked between expensive steps; when True the run stops with TriggerError.
    plot_style : 'light' or 'dark'
        White-background or black-background figures.

    Returns
    -------
    dict with the summary values, the output DataFrame and the written file paths.
    """
    if plot_style not in PLOT_STYLES:
        raise ValueError(f'plot_style must be one of {list(PLOT_STYLES)}')
    style, fg = PLOT_STYLES[plot_style]
    # Use a local style so the global matplotlib style set elsewhere in the GUI
    # (e.g. 'dark_background' by the old Localize backend) does not leak in.
    with plt.style.context(style):
        return _run_trigger(sensor_time, sensor_energy, out_dir, file_tag, p_value, main_energy_band,
                            utc_func, attitude_func, dpi, make_plots, plot_style, fg,
                            log, progress, is_cancelled)


def _run_trigger(sensor_time, sensor_energy, out_dir, file_tag, p_value, main_energy_band,
                 utc_func, attitude_func, dpi, make_plots, plot_style, fg,
                 log, progress, is_cancelled):
    os.makedirs(out_dir, exist_ok=True)
    total_steps = 6

    def report(step, text):
        log(text)
        if progress is not None:
            progress(step, total_steps, text)

    def check_cancel():
        if is_cancelled is not None and is_cancelled():
            raise TriggerError('Cancelled by user.')

    n_energy_bins = len(ENERGY_BINS) - 1
    energy_band_list = [(ENERGY_BINS[i], ENERGY_BINS[i + 1]) for i in range(n_energy_bins)]
    out_files = []

    def out_path(name):
        path = os.path.join(out_dir, f'{file_tag}_{name}')
        out_files.append(path)
        return path

    # ============================================================
    # Step 1-2: Shift times by the origin and build the N / P sets
    # ============================================================
    report(1, 'Step 1/6: preparing data')
    if len(sensor_time) != 8 or len(sensor_energy) != 8:
        raise TriggerError('Expected 8 detectors of data.')
    if all(len(t) == 0 for t in sensor_time):
        raise TriggerError('Input file contains no events.')

    origin = time_origin(sensor_time)
    sensor_data = [np.asarray(t, dtype=float) - origin for t in sensor_time]
    sensor_energy = [np.asarray(e, dtype=float) for e in sensor_energy]
    real_total_duration = np.max(np.concatenate(sensor_data))

    sensor_data.append(np.concatenate((sensor_data[0], sensor_data[1], sensor_data[2], sensor_data[3])))  # 'N'
    sensor_data.append(np.concatenate((sensor_data[4], sensor_data[5], sensor_data[6], sensor_data[7])))  # 'P'
    sensor_energy.append(np.concatenate((sensor_energy[0], sensor_energy[1], sensor_energy[2], sensor_energy[3])))
    sensor_energy.append(np.concatenate((sensor_energy[4], sensor_energy[5], sensor_energy[6], sensor_energy[7])))

    e_main_lo, e_main_hi = main_energy_band
    sensor_data_main = [
        sensor_data[i][(sensor_energy[i] >= e_main_lo) & (sensor_energy[i] < e_main_hi)]
        for i in range(10)
        ]
    log(f'Time origin = {origin} s (all times below are relative to it), duration = {real_total_duration:.4f} s')
    log(f'Main energy band = [{e_main_lo:g}, {e_main_hi:g}) keV: '
        f'{len(sensor_data_main[8]) + len(sensor_data_main[9])} of '
        f'{len(sensor_data[8]) + len(sensor_data[9])} events retained.')
    if len(sensor_data_main[8]) + len(sensor_data_main[9]) == 0:
        raise TriggerError('No events inside the main energy band.')

    # ============================================================
    # Step 3: Trigger search (main energy band only)
    # ============================================================
    report(2, 'Step 2/6: searching trigger (2 shifts x 13 bin sizes x 10 sensors)')
    trigger_info = np.empty(shape=[0, 4])
    n_combo = 2 * len(BIN_SIZE_LIST)
    combo_idx = 0
    for is_shift in range(2):
        for bin_size in BIN_SIZE_LIST:
            check_cancel()
            combo_idx += 1
            if progress is not None:
                progress(2, total_steps, f'Step 2/6: trigger search {combo_idx}/{n_combo} '
                                         f'(shift={is_shift}, bin={bin_size} s)')
            shifter = is_shift * 0.5 * bin_size
            # Complete bins only: a final bin that runs past the end of the data is dropped
            # (as in Step 4), so a partially-filled bin can neither drag the background fit
            # down nor be judged as a trigger. The edges are cut from the original arange so
            # the kept edges are bit-identical to before. 1e-9 guards against float round-off
            # when the duration is an exact multiple of the bin size.
            n_trigger_bins = int(np.floor((real_total_duration - shifter) / bin_size + 1e-9))
            if n_trigger_bins < 1:
                continue
            for data_idx in range(len(sensor_data_main)):
                bin_edges = np.arange(shifter, real_total_duration + bin_size, bin_size)[:n_trigger_bins + 1]
                hist, bin_edges = np.histogram(sensor_data_main[data_idx], bins=bin_edges, density=False)
                x_full = bin_edges[:-1]
                combo_label = f"shift={is_shift} bin_size={bin_size} sensor={SENSOR_LIST[data_idx]}(idx={data_idx})"
                background, threshold, converged_mask = iterative_bkg_fit(
                    x_full, hist, real_total_duration, bin_size, p_value=p_value,
                    label=combo_label, verbose=False)

                trigger_time_idx = np.nonzero(hist > threshold)[0]
                trigger_time = x_full[trigger_time_idx]
                if len(trigger_time) != 0:
                    trigger_info_temp = (np.vstack((trigger_time,
                                                    bin_size * np.ones(len(trigger_time)),
                                                    (data_idx) * np.ones(len(trigger_time)).astype(int),
                                                    is_shift * np.ones(len(trigger_time)).astype(int)))).T
                    trigger_info = np.concatenate((trigger_info, trigger_info_temp), axis=0)
                    log(f'  {combo_label}: {len(trigger_time)} triggering bin(s)')

    if len(trigger_info) == 0:
        raise TriggerError('No trigger found in any (shift, bin_size, sensor) combination.')

    t_start_raw = float(np.min(trigger_info[:, 0]))
    t_end_raw = float(np.max(trigger_info[:, 0] + trigger_info[:, 1]))
    min_trigger_time_bin = float(np.min(trigger_info[:, 1]))

    t_start = float(np.ceil(t_start_raw / BKG_BIN_SIZE) * BKG_BIN_SIZE)
    t_end = float(np.ceil(t_end_raw / BKG_BIN_SIZE) * BKG_BIN_SIZE)

    log("========== Trigger summary ==========")
    log(f"  energy band used                             = [{e_main_lo:g}, {e_main_hi:g}) keV")
    log(f"  number of triggering bins (all combinations) = {len(trigger_info)}")
    log(f"  smallest triggering bin size                 = {min_trigger_time_bin} s")
    log(f"  t_start (raw / snapped to {BKG_BIN_SIZE} s grid) = {t_start_raw:.4f} / {t_start:.4f} s")
    log(f"  t_end   (raw / snapped to {BKG_BIN_SIZE} s grid) = {t_end_raw:.4f} / {t_end:.4f} s")
    log("=====================================")

    # ============================================================
    # Step 4: Background level per detector (main band and each energy bin)
    # ============================================================
    check_cancel()
    report(3, 'Step 3/6: fitting background')
    n_bkg_bins = int(np.floor(real_total_duration / BKG_BIN_SIZE))
    bkg_bin_edges = np.arange(n_bkg_bins + 1) * BKG_BIN_SIZE
    bkg_bin_left = bkg_bin_edges[:-1]
    bkg_bin_mid = bkg_bin_left + 0.5 * BKG_BIN_SIZE

    burst_window_lo = max(0.0, t_start - BKG_EXCLUDE_BACKWARD)
    burst_window_hi = min(bkg_bin_edges[-1], t_end + BKG_EXCLUDE_FORWARD)
    bkg_fit_mask = (bkg_bin_left < burst_window_lo) | (bkg_bin_left >= burst_window_hi)

    log(f"  bkg_bin_size = {BKG_BIN_SIZE} s, grid = [0, {bkg_bin_edges[-1]:.1f}] s -> {n_bkg_bins} bins")
    log(f"  burst window (excluded) = [{burst_window_lo:.1f}, {burst_window_hi:.1f}] s, "
        f"bins used for fitting = {int(np.sum(bkg_fit_mask))} / {n_bkg_bins} "
        f"({int(np.sum(bkg_bin_left < burst_window_lo))} before + "
        f"{int(np.sum(bkg_bin_left >= burst_window_hi))} after)")
    if np.sum(bkg_bin_left < burst_window_lo) < 3 or np.sum(bkg_bin_left >= burst_window_hi) < 3:
        log("[WARNING] Very few background bins on one side of the burst; the quadratic "
            "background may be poorly constrained there.")

    bkg_rate_func_main = []
    bkg_rate_func_ebin = {}
    bkg_hist_main = []

    for sensor_idx in range(8):
        hist_bkg, _ = np.histogram(sensor_data_main[sensor_idx], bins=bkg_bin_edges, density=False)
        bkg_hist_main.append(hist_bkg)
        rate_func = fit_bkg_rate_model(bkg_bin_mid[bkg_fit_mask], hist_bkg[bkg_fit_mask], BKG_BIN_SIZE)
        bkg_rate_func_main.append(rate_func)

        fitted = rate_func(bkg_bin_mid[bkg_fit_mask]) * BKG_BIN_SIZE
        resid = hist_bkg[bkg_fit_mask] - fitted
        log(f"  {SENSOR_LIST[sensor_idx]}: mean counts/bin={np.mean(hist_bkg[bkg_fit_mask]):.2f}, "
            f"rate at t_start/t_end = {rate_func(t_start)[0]:.3f} / {rate_func(t_end)[0]:.3f} counts/s, "
            f"residual RMS={np.sqrt(np.mean(resid**2)):.3f} "
            f"(Poisson ~{np.sqrt(np.mean(hist_bkg[bkg_fit_mask])):.3f})")

        for ebin_idx in range(n_energy_bins):
            e_lo, e_hi = energy_band_list[ebin_idx]
            energy_mask = (sensor_energy[sensor_idx] >= e_lo) & (sensor_energy[sensor_idx] < e_hi)
            hist_e, _ = np.histogram(sensor_data[sensor_idx][energy_mask], bins=bkg_bin_edges, density=False)
            bkg_rate_func_ebin[(sensor_idx, ebin_idx)] = fit_bkg_rate_model(
                bkg_bin_mid[bkg_fit_mask], hist_e[bkg_fit_mask], BKG_BIN_SIZE)

    bkg_rate_func_main.append(sum_rate_models([bkg_rate_func_main[i] for i in range(0, 4)]))  # 'N'
    bkg_rate_func_main.append(sum_rate_models([bkg_rate_func_main[i] for i in range(4, 8)]))  # 'P'

    bkg_coef_output = pd.DataFrame({
        'Sensor': SENSOR_LIST,
        'Energy Band [keV]': [f'{e_main_lo:g}-{e_main_hi:g}'] * len(SENSOR_LIST),
        'c0 [counts/s]':   [f.coef[0] for f in bkg_rate_func_main],
        'c1 [counts/s^2]': [f.coef[1] for f in bkg_rate_func_main],
        'c2 [counts/s^3]': [f.coef[2] for f in bkg_rate_func_main],
        'Rate at t_start [counts/s]': [f(t_start)[0] for f in bkg_rate_func_main],
        'Rate at t_end [counts/s]':   [f(t_end)[0] for f in bkg_rate_func_main],
        'Bkg Bin Size [s]': BKG_BIN_SIZE,
        'Excluded From [s]': burst_window_lo,
        'Excluded To [s]': burst_window_hi,
        'first_trigger_time [s]': t_start_raw,
        'Time Origin [s]': origin,
        })
    bkg_coef_path = out_path('bkgcoef.csv')
    bkg_coef_output.to_csv(bkg_coef_path, index=False)

    if make_plots:
        fig_bkg, ax_bkg = plt.subplots(2, 4, figsize=(14, 6), sharex=True)
        t_dense = np.linspace(0, bkg_bin_edges[-1], 2000)
        for sensor_idx in range(8):
            ax = ax_bkg[sensor_idx // 4, sensor_idx % 4]
            ax.step(bkg_bin_left, bkg_hist_main[sensor_idx] / BKG_BIN_SIZE, where='post',
                    color='#99ccff' if sensor_idx < 4 else '#ff9999', linewidth=0.8, zorder=1)
            ax.axvspan(burst_window_lo, burst_window_hi, facecolor='gray', alpha=0.25, zorder=0)
            ax.plot(t_dense, bkg_rate_func_main[sensor_idx](t_dense),
                    color=fg, linestyle='--', linewidth=1.2, zorder=2)
            ax.text(0.5, 0.92, SENSOR_LIST[sensor_idx], transform=ax.transAxes, color=fg,
                    ha='center', va='center', fontweight='bold', fontsize=10, zorder=3)
            ax.tick_params(axis='both', which='major', labelsize=9)
        fig_bkg.supxlabel(f'Time - {origin:g} [s]', fontsize=10)
        fig_bkg.supylabel('Count Rate [#/s]', fontsize=10)
        fig_bkg.suptitle(f'Background fit, {e_main_lo:g}-{e_main_hi:g} keV '
                         f'({BKG_BIN_SIZE} s bins, masked region shaded)', fontsize=11)
        fig_bkg.tight_layout()
        bkgfit_path = out_path(f'bkgfit_bkgBin_{BKG_BIN_SIZE}s.png')
        _savefig(fig_bkg, bkgfit_path, dpi)

    # ============================================================
    # Step 4b: Multi-panel light curve plots
    # ============================================================
    check_cancel()
    report(4, 'Step 4/6: plotting light curves')
    first_trigger_time = t_start_raw
    if make_plots:
        if min_trigger_time_bin >= 0.1:
            plot_bin_list = [min_trigger_time_bin, CUMULATIVE_BIN_SIZE]
        else:
            plot_bin_list = [min_trigger_time_bin, 0.1, CUMULATIVE_BIN_SIZE]
        for bin_size in plot_bin_list:
            _plot_multipanel_lightcurve(sensor_data_main, bkg_rate_func_main, bin_size,
                                        real_total_duration, p_value, t_start, t_end,
                                        first_trigger_time, out_path(f'lightcurve_bin_{bin_size}s.png'), dpi, fg)

    # ============================================================
    # Step 5: Cumulative light curve -> T50 / T90
    # ============================================================
    check_cancel()
    report(5, 'Step 5/6: cumulative light curve, T50 / T90')
    np_unit_indices = {'N': 8, 'P': 9}
    np_total_src_count = {}
    for unit_label, unit_idx in np_unit_indices.items():
        n_obs = int(np.sum((sensor_data_main[unit_idx] >= burst_window_lo) & (sensor_data_main[unit_idx] < burst_window_hi)))
        n_bkg = integrate_rate(bkg_rate_func_main[unit_idx], burst_window_lo, burst_window_hi)
        np_total_src_count[unit_label] = n_obs - n_bkg
        log(f'  unit {unit_label}: observed={n_obs}, background={n_bkg:.2f}, '
            f'source={np_total_src_count[unit_label]:.2f} counts in [{burst_window_lo:.1f}, {burst_window_hi:.1f}] s')

    selected_unit_label = max(np_total_src_count, key=np_total_src_count.get)
    selected_unit_idx = np_unit_indices[selected_unit_label]
    log(f'  selected unit for cumulative light curve: {selected_unit_label}')

    window_front = max(0.0, t_start - TRIGGER_BACKWARD_TIME)
    window_back = min(bkg_bin_edges[-1], t_end + TRIGGER_FORWARD_TIME)
    n_cum_bins = int(round((window_back - window_front) / CUMULATIVE_BIN_SIZE))
    cum_bin_edges = window_front + np.arange(n_cum_bins + 1) * CUMULATIVE_BIN_SIZE
    cum_bin_left = cum_bin_edges[:-1]
    cum_bin_mid = cum_bin_left + 0.5 * CUMULATIVE_BIN_SIZE

    hist_cum, _ = np.histogram(sensor_data_main[selected_unit_idx], bins=cum_bin_edges, density=False)
    bkg_cum = bkg_rate_func_main[selected_unit_idx](cum_bin_mid) * CUMULATIVE_BIN_SIZE
    hist_src = hist_cum - bkg_cum
    hist_src_cumsum = np.cumsum(hist_src)

    n_pre_bins = int(round(TRIGGER_BACKWARD_TIME / CUMULATIVE_BIN_SIZE))
    zero_point_residual = float(np.mean(hist_src_cumsum[:n_pre_bins])) if n_pre_bins > 0 else np.nan
    total_flux = float(np.mean(
        hist_src_cumsum[int(len(hist_src_cumsum) - (TRIGGER_FORWARD_TIME - TRIGGER_FORWARD_GAP)/CUMULATIVE_BIN_SIZE):]))
    log(f"  window = [{window_front:.1f}, {window_back:.1f}] s ({n_cum_bins} bins), "
        f"residual zero point = {zero_point_residual:.3f}, total_flux = {total_flux:.3f} counts")

    T25 = find_crossing_time(hist_src_cumsum, total_flux * 0.25, window_front, CUMULATIVE_BIN_SIZE, side='last', label='T25', log=log)
    T75 = find_crossing_time(hist_src_cumsum, total_flux * 0.75, window_front, CUMULATIVE_BIN_SIZE, side='first', label='T75', log=log)
    T50 = T75 - T25
    T05 = find_crossing_time(hist_src_cumsum, total_flux * 0.05, window_front, CUMULATIVE_BIN_SIZE, side='last', label='T05', log=log)
    T95 = find_crossing_time(hist_src_cumsum, total_flux * 0.95, window_front, CUMULATIVE_BIN_SIZE, side='first', label='T95', log=log)
    T90 = T95 - T05
    log(f"  T05={T05:.3f} s, T25={T25:.3f} s, T75={T75:.3f} s, T95={T95:.3f} s")
    log(f"  T50={T50:.3f} s, T90={T90:.3f} s")

    if make_plots:
        accumulative_path = out_path(f'accumulative_cumBin_{CUMULATIVE_BIN_SIZE}s_unit_{SENSOR_LIST[selected_unit_idx]}.png')
        _plot_accumulative(cum_bin_left, hist_src_cumsum, total_flux, window_front, window_back,
                           T05, T25, T75, T95, first_trigger_time, accumulative_path, dpi)
        plot_paths = {'bkgfit': bkgfit_path, 'accumulative': accumulative_path}
    else:
        plot_paths = {}

    # ============================================================
    # Step 6: Source / background counts inside T90
    # ============================================================
    check_cancel()
    report(6, 'Step 6/6: source / background counts in T90')
    main_bkg_count_list = []
    main_src_count_list = []
    sensor_bkg_count_list = []
    sensor_src_count_list = []
    for sensor_idx in range(8):
        t_main = sensor_data_main[sensor_idx]
        n_obs = int(np.sum((t_main >= T05) & (t_main < T95)))
        bkg_val = integrate_rate(bkg_rate_func_main[sensor_idx], T05, T95)
        main_bkg_count_list.append(max(bkg_val, 0))
        main_src_count_list.append(max(n_obs - bkg_val, 0))

        bkg_counts_per_ebin = []
        src_counts_per_ebin = []
        for ebin_idx in range(n_energy_bins):
            e_lo, e_hi = energy_band_list[ebin_idx]
            energy_mask = (sensor_energy[sensor_idx] >= e_lo) & (sensor_energy[sensor_idx] < e_hi)
            t_in_band = sensor_data[sensor_idx][energy_mask]

            n_obs = int(np.sum((t_in_band >= T05) & (t_in_band < T95)))
            bkg_val = integrate_rate(bkg_rate_func_ebin[(sensor_idx, ebin_idx)], T05, T95)
            src_val = n_obs - bkg_val

            bkg_counts_per_ebin.append(max(bkg_val, 0))
            src_counts_per_ebin.append(max(src_val, 0))
        sensor_bkg_count_list.append(bkg_counts_per_ebin)
        sensor_src_count_list.append(src_counts_per_ebin)

    band_summary = []
    src_tot = sum(main_src_count_list)
    bkg_tot = sum(main_bkg_count_list)
    band_summary.append((f'{e_main_lo:g}-{e_main_hi:g} (main)', src_tot, bkg_tot,
                         src_tot / np.sqrt(bkg_tot) if bkg_tot > 0 else np.nan))
    for ebin_idx in range(n_energy_bins):
        e_lo, e_hi = energy_band_list[ebin_idx]
        src_tot = sum(sensor_src_count_list[s][ebin_idx] for s in range(8))
        bkg_tot = sum(sensor_bkg_count_list[s][ebin_idx] for s in range(8))
        band_summary.append((f'{int(e_lo)}-{int(e_hi)}', src_tot, bkg_tot,
                             src_tot / np.sqrt(bkg_tot) if bkg_tot > 0 else np.nan))
    for name, s, b, sig in band_summary:
        log(f"  {name:>16} keV: all-detector SRC={s:9.2f}, BKG={b:9.2f}, SRC/sqrt(BKG)={sig:6.2f}")

    # Trigger UTC and attitude come from the data instead of the simulation truth
    trigger_utc = utc_func(t_start_raw + origin) if utc_func is not None else ''
    trigger_mid_time = (T25 + T75)/2
    attitude = attitude_func(trigger_mid_time + origin) if attitude_func is not None else {}

    src_bkg_dict = {}
    for sensor_idx, name in enumerate(SENSOR_NAMES):
        src_bkg_dict[f'{name} SRC Count ({e_main_lo:g}-{e_main_hi:g}keV)'] = [main_src_count_list[sensor_idx]]
    for sensor_idx, name in enumerate(SENSOR_NAMES):
        src_bkg_dict[f'{name} BKG Count ({e_main_lo:g}-{e_main_hi:g}keV)'] = [main_bkg_count_list[sensor_idx]]
    for sensor_idx, name in enumerate(SENSOR_NAMES):
        for ebin_idx in range(n_energy_bins):
            e_lo = int(energy_band_list[ebin_idx][0])
            e_hi = int(energy_band_list[ebin_idx][1])
            src_bkg_dict[f'{name} SRC Count ({e_lo}-{e_hi}keV)'] = [sensor_src_count_list[sensor_idx][ebin_idx]]
    for sensor_idx, name in enumerate(SENSOR_NAMES):
        for ebin_idx in range(n_energy_bins):
            e_lo = int(energy_band_list[ebin_idx][0])
            e_hi = int(energy_band_list[ebin_idx][1])
            src_bkg_dict[f'{name} BKG Count ({e_lo}-{e_hi}keV)'] = [sensor_bkg_count_list[sensor_idx][ebin_idx]]

    trigger_output = pd.DataFrame({
        'Trigger UTC': [trigger_utc],
        'Trigger Min Time Bin': [min_trigger_time_bin],
        'T50': [round(T50, 3)],
        'T90': [round(T90, 3)],
        **src_bkg_dict,
        **{k: [v] for k, v in attitude.items()},
        # Extra information (not in the research output)
        'Trigger Time [s]': [t_start_raw + origin],
        'Trigger End Time [s]': [t_end_raw + origin],
        'T05 [s]': [T05 + origin], 'T25 [s]': [T25 + origin],
        'T75 [s]': [T75 + origin], 'T95 [s]': [T95 + origin],
        'Selected Unit': [selected_unit_label],
        'Main Energy Band [keV]': [f'{e_main_lo:g}-{e_main_hi:g}'],
        'Threshold P-value': [p_value],
        'Time Origin [s]': [origin],
        })
    trigger_output_path = out_path('trigger_output.csv')
    trigger_output.to_csv(trigger_output_path, index=False)
    log(f'Saved trigger output CSV ({trigger_output.shape[1]} columns): {trigger_output_path}')

    return {
        'trigger_output': trigger_output,
        'trigger_output_path': trigger_output_path,
        'out_dir': out_dir,
        'files': out_files,
        'trigger_utc': trigger_utc,
        'trigger_time': t_start_raw + origin,
        'trigger_end_time': t_end_raw + origin,
        'min_trigger_time_bin': min_trigger_time_bin,
        'selected_unit': selected_unit_label,
        'T05': T05 + origin, 'T25': T25 + origin, 'T75': T75 + origin, 'T95': T95 + origin,
        'T50': T50, 'T90': T90,
        'band_summary': band_summary,
        'main_energy_band': (e_main_lo, e_main_hi),
        'p_value': p_value,
        'time_origin': origin,
        'plot_paths': plot_paths,
        'plot_style': plot_style,
    }


#====================
### plots ###
def _plot_multipanel_lightcurve(sensor_data_main, bkg_rate_func_main, bin_size, real_total_duration,
                                p_value, t_start, t_end, first_trigger_time, path, dpi, fg='black'):
    """Research-style 2x5 light curve with the Step 4 background and threshold."""
    bin_edges_full = np.arange(0, real_total_duration + bin_size, bin_size)
    window_front_plot = t_start - TRIGGER_BACKWARD_TIME
    window_back_plot = t_end + TRIGGER_FORWARD_TIME
    sensor_data_for_plot = [
        sensor_data_main[i][np.logical_and(sensor_data_main[i] >= window_front_plot,
                                           sensor_data_main[i] <= window_back_plot)]
        for i in range(10)
        ]

    plot_hist_list = []
    for plot_order in PLOT_ORDER_LIST:
        hist_plot, _ = np.histogram(sensor_data_for_plot[plot_order], bins=bin_edges_full, density=False)
        plot_hist_list.append(hist_plot / bin_size)
    single_indices = [0, 1, 2, 3, 5, 6, 7, 8]
    set_indices = [4, 9]
    plot_max_single_sensor = max(np.max(plot_hist_list[i]) for i in single_indices)
    plot_max_sensor_set = max(np.max(plot_hist_list[i]) for i in set_indices)

    fig1, ax1 = plt.subplots(2, 5, figsize=(10, 5))
    bin_mid = bin_edges_full[:-1] + 0.5 * bin_size
    for plot_idx, plot_order in enumerate(PLOT_ORDER_LIST):
        ax = PLOT_AXS[plot_idx]
        hist = np.append(plot_hist_list[plot_idx] * bin_size, plot_hist_list[plot_idx][-1] * bin_size)
        ax1[ax[0], ax[1]].step(bin_edges_full - first_trigger_time, hist/bin_size, where='post',
                               color=PLOT_COLOR_LIST[plot_idx], linewidth=1, zorder=1)
        bkg_rate = bkg_rate_func_main[plot_order](bin_mid)
        bkg_counts = bkg_rate * bin_size
        threshold = poisson.ppf(1 - p_value/(real_total_duration/bin_size), bkg_counts)
        ax1[ax[0], ax[1]].plot(bin_edges_full[:-1] - first_trigger_time, bkg_rate,
                               linestyle='--', color=fg, linewidth=1, zorder=2)
        ax1[ax[0], ax[1]].plot(bin_edges_full[:-1] - first_trigger_time, threshold/bin_size,
                               linestyle=':', color=fg, linewidth=1, zorder=2)
        ax1[ax[0], ax[1]].set_xlim([window_front_plot - first_trigger_time,
                                    window_back_plot - first_trigger_time])
        y_max = plot_max_single_sensor if plot_idx not in (4, 9) else plot_max_sensor_set
        if y_max == 0:
            y_max = 1
        ax1[ax[0], ax[1]].set_ylim(0, y_max + 0.15 * y_max)
        ax1[ax[0], ax[1]].tick_params(axis='both', which='major', labelsize=10)
        if ax[0] == 0:
            ax1[ax[0], ax[1]].set_xticklabels([])
        ax1[ax[0], ax[1]].text(0.2, 0.9, f'{SENSOR_LIST[plot_order]}', color=fg, fontweight='bold',
                               fontsize=10, horizontalalignment='center', verticalalignment='center',
                               transform=ax1[ax[0], ax[1]].transAxes, zorder=3)
    fig1.supxlabel('Time since trigger [s]', fontsize=10)
    fig1.supylabel('Count Rate [#/s]', fontsize=10)
    fig1.tight_layout()
    _savefig(fig1, path, dpi)


def _plot_accumulative(cum_bin_left, hist_src_cumsum, total_flux, window_front, window_back,
                       T05, T25, T75, T95, first_trigger_time, path, dpi):
    """Research-style cumulative light curve with T05/T25/T75/T95."""
    fig = plt.figure()
    plt.step(cum_bin_left - first_trigger_time, hist_src_cumsum, where='post', zorder=1)
    for level in [0.0, 0.05, 0.25, 0.75, 0.95, 1.0]:
        plt.hlines(y=total_flux * level, xmin=window_front-first_trigger_time, xmax=window_back-first_trigger_time,
                   color='gray', linestyles=':', zorder=2)
    ymax = np.max(hist_src_cumsum)
    plt.vlines(x=T05 - first_trigger_time, ymin=0, ymax=ymax, color='r', linestyles='--', zorder=4)
    plt.vlines(x=T25 - first_trigger_time, ymin=0, ymax=ymax, color='b', linestyles='--', zorder=3)
    plt.vlines(x=T75 - first_trigger_time, ymin=0, ymax=ymax, color='b', linestyles='--', zorder=3)
    plt.vlines(x=T95 - first_trigger_time, ymin=0, ymax=ymax, color='r', linestyles='--', zorder=4)
    plt.xlabel('Time since trigger [s]')
    plt.ylabel('Accumulative Count [#]')
    fig.tight_layout()
    _savefig(fig, path, dpi)


#====================
### decoder output -> trigger input ###
# GUI sensor label -> detector name used by the algorithm
# (better_trigger_localize/localization_functions.convert_DFcolumn_PN_to_MS)
# P = Master (GTM ID 0), N = Slave (GTM ID 1)
GUI_TO_DETECTOR = {
    'M1': 'PP', 'M2': 'PT', 'M3': 'PB', 'M4': 'PN',
    'S1': 'NN', 'S2': 'NT', 'S3': 'NB', 'S4': 'NP',
}
DETECTOR_TO_GUI = {v: k for k, v in GUI_TO_DETECTOR.items()}

TIME_COLUMN = 'Relative Time'
ENERGY_COLUMN = 'ADC'  # treated as keV for now
SENSOR_COLUMN = 'Sensor Name'
UTC_COLUMNS = ['Day of Year', 'Hour', 'Minute', 'Second', 'Subsecond']
ATTITUDE_COLUMNS = ['X', 'Y', 'Z', 'Q1', 'Q2', 'Q3', 'Q4']

# Unit of the 1-byte 'Subsecond' field of the sync packet.
# NOT YET CONFIRMED against the ICD: assumed 1/256 s.
SUBSECOND_UNIT_S = 1.0 / 256


def load_events(csv_path):
    """Read the decoder output. Returns a DataFrame."""
    df = pd.read_csv(csv_path, sep=',')
    missing = [c for c in (TIME_COLUMN, ENERGY_COLUMN, SENSOR_COLUMN) if c not in df.columns]
    if missing:
        raise ValueError(f'Input file is missing column(s): {", ".join(missing)}')
    return df


def slice_time(df, t0, t1):
    """Keep events with t0 <= Relative Time <= t1 (same rule as slice_GTI)."""
    return df[(df[TIME_COLUMN] >= t0) & (df[TIME_COLUMN] <= t1)]


def split_detectors(df):
    """Return (sensor_time, sensor_energy), 8 arrays each, in SENSOR_NAMES order.
    Row order inside each detector follows the file."""
    grouped = df.groupby(SENSOR_COLUMN, sort=False)
    names = set(grouped.groups.keys())
    sensor_time, sensor_energy = [], []
    for det in SENSOR_NAMES:
        gui_name = DETECTOR_TO_GUI[det]
        if gui_name in names:
            group = grouped.get_group(gui_name)
            sensor_time.append(np.array(group[TIME_COLUMN]))
            sensor_energy.append(np.array(group[ENERGY_COLUMN]))
        else:
            sensor_time.append(np.array([], dtype=float))
            sensor_energy.append(np.array([], dtype=float))
    return sensor_time, sensor_energy


def year_from_filename(path):
    """First 4-digit year (2000-2099) found in the file name, or None."""
    match = re.search(r'(?<!\d)(20\d{2})(?!\d)', os.path.basename(path))
    return int(match.group(1)) if match else None


def _nearest_row(df, abs_time):
    idx = (df[TIME_COLUMN] - abs_time).abs().idxmin()
    return df.loc[idx]


def make_utc_func(df, year):
    """UTC of the sync time stamp of the event nearest to a given Relative Time."""
    if not all(c in df.columns for c in UTC_COLUMNS):
        return None

    def utc_func(abs_time):
        row = _nearest_row(df, abs_time)
        doy, hour, minute, second = (int(row[c]) for c in UTC_COLUMNS[:4])
        subsecond = float(row['Subsecond']) * SUBSECOND_UNIT_S
        if year is None:
            return f'????-DOY{doy:03d} {hour:02d}:{minute:02d}:{second + subsecond:09.6f}'
        t = datetime(year, 1, 1) + timedelta(days=doy - 1, hours=hour, minutes=minute,
                                             seconds=second + subsecond)
        return t.strftime('%Y-%m-%d %H:%M:%S.%f')

    return utc_func


def make_attitude_func(df):
    """Raw X, Y, Z, Q1..Q4 of the event nearest to a given Relative Time (no conversion)."""
    cols = [c for c in ATTITUDE_COLUMNS if c in df.columns]
    if not cols:
        return None

    def attitude_func(abs_time):
        row = _nearest_row(df, abs_time)
        return {c: row[c] for c in cols}

    return attitude_func


def output_dir_for(input_path, default_dir):
    """Folder for the Find Trigger outputs.
    If the input lies under a 'level_1' folder, the same sub-folder under the sibling
    'level_2' is used, e.g. .../level_1/test/x.csv -> .../level_2/test/.
    Otherwise default_dir is used."""
    parts = list(os.path.abspath(os.path.dirname(input_path)).split(os.sep))
    if 'level_1' in parts:
        idx = len(parts) - 1 - parts[::-1].index('level_1')  # last 'level_1' in the path
        parts[idx] = 'level_2'
        return os.sep.join(parts) or os.sep
    return os.path.abspath(default_dir)


def output_tag(input_path, main_energy_band, time_slice=None):
    """File prefix: <input name>_main<lo>-<hi>keV[_t<start>-<end>s].
    Different energy bands / time slices never overwrite each other."""
    base = os.path.basename(input_path)
    lo, hi = main_energy_band
    tag = f'{base}_main{lo:g}-{hi:g}keV'
    if time_slice is not None:
        tag += f'_t{time_slice[0]:g}-{time_slice[1]:g}s'
    return tag

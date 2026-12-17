#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# =============================================================================
#  GRB trigger search / background fitting / T50, T90 / source & background counts
#  Author  : Jillian Wu
#  Version : 2026/09/23 (latest algorithm)
# =============================================================================
#
#  與舊版的差異（演算法層面）
#  -----------------------------------------------------------------------------
#  Step 3  找 trigger
#          沿用 2nd-order 背景迭代法，掃過所有 (shift, bin_size, sensor) 組合，
#          但只使用 main_energy_band (50-300 keV) 內的事件。
#          取出 t_start（最早 trigger bin 的左緣）與 t_end（最晚 trigger bin 的右緣），
#          兩者再向上對齊到 bkg_bin_size 網格。
#
#  Step 4  建立 background level
#          對每個 detector（main band 以及每個 energy bin）統一使用
#          bkg_bin_size (= 1 s) 的網格，把 [t_start - 10 s, t_end + 10 s] 整段挖掉；
#          挖掉的區段不接合，直接以剩餘的前段 + 後段做一次 2nd-order polynomial fit，
#          擬合結果存成連續的 rate 函數 r(t) [counts/s]。
#
#  Step 5  Cumulative light curve -> T50 / T90
#          以 Step 4 的 main band 背景，比較 burst window 內 N / P 兩個 unit 的 src，
#          選出較高者；將該 unit 四片 detector 的 src 直接相加，以
#          cumulative_bin_size (1 ms) 畫累積曲線（不做 zero point correction），
#          再以相同方式求 T05 / T25 / T75 / T95 -> T50 / T90。
#
#  Step 6  回報 T90 內的 src / bkg count（main band + 6 個 energy bin）
#          src = 落在 [T05, T95) 內的實際光子數 - ∫ r(t) dt
#          bkg = ∫ r(t) dt
#          （以積分取代逐 bin 加總，因此與網格無關；兩者最後皆截為非負值）
# =============================================================================

### package ###
import numpy as np
import pandas as pd
from itertools import product
from datetime import datetime
import matplotlib.pyplot as plt
plt.style.use('default')

from sklearn.preprocessing import StandardScaler
from sklearn.preprocessing import PolynomialFeatures
from sklearn.linear_model import LinearRegression
from sklearn.pipeline import make_pipeline

from scipy.stats import poisson
#====================

### variable ###

# ---- Input source ------------------------------------------------------------
# True : self-defined simulated GRB
# False: GRB taken from the effective-area table
is_self_defined_simulated_GRB = True

# ---- Spectrum type (only used when reading from the effective-area table) ----
#table_number = 1 # medium energy
#table_number = 2 # hard energy
table_number = 3 # soft energy

if table_number ==1:
    spectrum_type = 'medium'
elif table_number ==2:
    spectrum_type = 'hard'
elif table_number ==3:
    spectrum_type = 'soft'

if is_self_defined_simulated_GRB:
    # A self-defined GRB overrides the table selection above
    table_number = None
    spectrum_type = 'self-defined'

# ---- GRB properties ----------------------------------------------------------
test_fluence = 4e-6 # erg/cm^2

grb_theta = 135 # deg, in mass-model coordinates
grb_phi   = 120 # deg, in mass-model coordinates

# ---- Spectral parameters (alpha, E_peak) used in the input file names --------
GT_alpha = '-0p5'
GT_E_peak = 100

# ---- Suffix appended to every output file name -------------------------------
suffix_for_output = '6bins_for_thesis_appendix_v2'

# ---- Time settings -----------------------------------------------------------
bin_size_list = [0.001, 0.002, 0.005 ,0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10] # s, scanned in the trigger search
trigger_backward_time = 30 # s, window extends this far before t_start (plots / cumulative curve)
trigger_forward_time  = 30 # s, window extends this far after  t_end   (plots / cumulative curve)
trigger_forward_gap   = 10 # s, skipped after t_end before averaging the cumulative plateau

# ---- New algorithm settings --------------------------------------------------
# Bin size used to FIT the background (Step 4). Large enough that counts per bin
# stay high and the 2nd-order polynomial fit is stable.
bkg_bin_size = 1.0   # s

# Bin size used to DRAW the cumulative light curve, and hence the time resolution of
# T05 / T25 / T75 / T95 (Step 5). Independent of bkg_bin_size: the background is kept
# as a continuous rate function, so it can be evaluated directly on this finer grid.
# NOTE: to keep the cumulative grid a sub-grid of the background grid, this value
#       should divide bkg_bin_size exactly (1, 0.5, 0.2, 0.1, 0.01, 0.005, 0.001, ...).
cumulative_bin_size = 0.001   # s

# Extent of the region masked out before fitting the background, measured from
# t_start / t_end (both already snapped onto the bkg_bin_size grid).
bkg_exclude_backward = 10   # s, before t_start
bkg_exclude_forward  = 10   # s, after  t_end
# ------------------------------------------------------------------------------

# ---- Plot layout -------------------------------------------------------------
plot_order_list = [6, 7, 5, 4, 9, # 'PT', 'PB', 'PP', 'PN', 'P'  (top row)
                   2, 3, 1, 0, 8] # 'NT', 'NB', 'NP', 'NN', 'N'  (bottom row)
plot_axs = list(product([0, 1], [0, 1, 2, 3, 4]))
plot_color_list = ['#ff9999', '#ff9999', '#ff9999', '#ff9999', '#ff6666',   # P side: red
                   '#99ccff', '#99ccff', '#99ccff', '#99ccff', '#6699ff',]  # N side: blue
sensor_list = ['NN', 'NP', 'NT', 'NB', 'PN', 'PP', 'PT', 'PB', 'N', 'P']

# ---- Main energy band --------------------------------------------------------
# Everything that is NOT done per energy bin -- the trigger search, the N/P unit
# selection, the cumulative light curve and therefore T50 / T90 -- is restricted to
# this band instead of the full recorded energy range.
main_energy_band = (50, 300)   # keV, [lo, hi)

# ---- Energy bins -------------------------------------------------------------
# Each bin gets its OWN background fit and its own reported counts. These bins are
# independent of, and partly overlap with, main_energy_band.
#energy_bins = np.linspace(50, 500, 10)  # 9 bins: [50,100), [100,150), ..., [450,500)
energy_bins = np.array([50, 100, 150, 200, 250, 350, 500])  # 6 bins: [50,100), [100,150), [150,200), [200,250), [250,350), [350,500)
n_energy_bins = len(energy_bins) - 1    # = 6

energy_band_list = [(energy_bins[i], energy_bins[i + 1]) for i in range(n_energy_bins)]
#====================

### function ###
def fit_bkg(input_x, input_y, output_x):
    """
    Single 2nd-order polynomial background fit, evaluated on output_x.
    Used only by the trigger search (Step 3).
    """
    if len(input_x) == 0 or len(output_x) == 0:
        print(f"Warning: Empty array! input_x len={len(input_x)}, output_x len={len(output_x)}")
        return np.array([])

    # Standardise x and y before fitting (better-conditioned regression)
    scaler_x, scaler_y = StandardScaler(), StandardScaler()
    train_x = scaler_x.fit_transform(input_x[..., None]) # [..., None] == .reshape(-1, 1)
    train_y = scaler_y.fit_transform(input_y[..., None])
    # Fit the model
    model = make_pipeline(PolynomialFeatures(2), LinearRegression())
    model.fit(train_x, train_y.ravel())
    # Predict and transform back to the original scale
    Predictions = scaler_y.inverse_transform(
        model.predict(scaler_x.transform(output_x[..., None])).reshape(-1, 1)
    )
    return Predictions.flatten()


def fit_bkg_rate_model(input_x, input_y, bin_size):
    """
    Fit a 2nd-order polynomial to (input_x, input_y), where input_y is counts per
    `bin_size` bin, and return a CONTINUOUS background RATE function r(t) [counts/s].

    Returning a callable instead of an array on a fixed grid means the same model can
    later be evaluated on any grid (Step 5's cumulative grid) or integrated over an
    arbitrary interval (Step 6's [T05, T95)), so nothing is tied to the bin size that
    happened to be used for fitting.

    The returned rate is clipped at 0: a polynomial extrapolated into a low-count
    energy band can dip below zero, which is unphysical for a background rate.

    The unclipped polynomial coefficients in physical units are attached as
    rate_func.coef = [c0, c1, c2], with r(t) = c0 + c1*t + c2*t^2 [counts/s].
    """
    if len(input_x) < 3:
        raise ValueError(f"Not enough bins to fit background: only {len(input_x)} available.")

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

    # ---- 將標準化空間的係數換回原始時間軸（clip 之前的多項式）-----------------------
    #   標準化空間 : y_s = b0 + b1*x_s + b2*x_s^2
    #                其中 x_s = (t - mu_x) / s_x,  y_s = (y - mu_y) / s_y
    #   原始時間軸 : y   = C0 + C1*t + C2*t^2      [counts/bin]
    #   最後再除以 bin_size -> r(t) = c0 + c1*t + c2*t^2   [counts/s]
    lr = model.named_steps['linearregression']
    b0 = lr.intercept_ + lr.coef_[0]          # PolynomialFeatures 輸出順序為 [1, x, x^2]；coef_[0] 為常數欄的係數
    b1, b2 = lr.coef_[1], lr.coef_[2]
    mu_x, s_x = scaler_x.mean_[0], scaler_x.scale_[0]
    mu_y, s_y = scaler_y.mean_[0], scaler_y.scale_[0]
    k1, k2 = b1 / s_x, b2 / s_x**2
    c2 = s_y * k2
    c1 = s_y * (k1 - 2.0 * k2 * mu_x)
    c0 = mu_y + s_y * (b0 - k1 * mu_x + k2 * mu_x**2)
    rate_func.coef = np.array([c0, c1, c2]) / bin_size   # counts/bin -> counts/s

    return rate_func


def sum_rate_models(rate_func_list):
    """
    Combine several detectors' background rate functions into one (for the N / P sets).

    NOTE: the combined function is the sum of the individually CLIPPED rates, whereas
    the attached .coef is the sum of the UNCLIPPED coefficients. The two agree only as
    long as none of the member rates is clipped at 0 within the time range of interest.
    """
    def rate_func(output_x):
        output_x = np.atleast_1d(np.asarray(output_x, dtype=float))
        return np.sum([f(output_x) for f in rate_func_list], axis=0)
    rate_func.coef = np.sum([f.coef for f in rate_func_list], axis=0)
    return rate_func


def integrate_rate(rate_func, t_lo, t_hi, n_sample=2001):
    """
    Integrate a background rate function over [t_lo, t_hi] -> expected background counts.

    The underlying model is a (clipped) quadratic, so a fine trapezoid rule is
    accurate to a negligible level in practice, and remains correct even where the
    clipping at 0 introduces a kink.
    """
    if t_hi <= t_lo:
        return 0.0
    ts = np.linspace(t_lo, t_hi, n_sample)
    return float(np.trapz(rate_func(ts), ts))


def iterative_bkg_fit(x_full, hist_full, real_total_duration, bin_size, label="",
                      max_iter=50, verbose=True):
    """
    Iterative background fit (used ONLY by the trigger search in Step 3):
      1. Fit a 2nd-order polynomial background, and derive the Poisson threshold,
         using the currently-included bins.
      2. Drop (from the fitting sample only) every bin whose count > threshold.
      3. Repeat until the mask no longer changes (converged), or max_iter is reached.

    Returns the converged background, the threshold and the final mask
    (True = bin used in the final fit, False = bin excluded as a trigger / source bin),
    all defined over x_full / hist_full.
    """
    mask = np.ones(len(hist_full), dtype=bool)
    background = None
    threshold = None
    for iteration in range(1, max_iter + 1):
        x_fit = x_full[mask]
        y_fit = hist_full[mask]
        if len(y_fit) < 3:
            # Too few bins left to fit; fall back to the previous iteration's result
            print(f"[iterative_bkg_fit] {label}: WARNING - ran out of bins to fit at iteration "
                  f"{iteration}; using last valid background/mask.")
            break
        background = fit_bkg(x_fit, y_fit, x_full)

        # False-alarm probability of 0.001 over the whole observation, Bonferroni-
        # corrected by the number of bins
        threshold = poisson.ppf(1 - 0.001/(real_total_duration/bin_size), background)
        exceed = hist_full > threshold
        new_mask = ~exceed
        n_excluded_this_iter = int(np.sum(mask & ~new_mask))  # newly excluded w.r.t. the previous mask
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


def find_crossing_time(cumsum, level, grid_origin, grid_bin, side='first', label=""):
    """
    Find where the cumulative curve crosses `level`, replicating the original
    sign-change logic. A crossing between samples idx and idx+1 is reported as
    t = grid_origin + (idx + 1) * grid_bin, i.e. the left edge of bin idx+1 on the
    cumulative grid (the same time axis used when the curve is drawn with
    plt.step(cum_bin_left, ..., where='post')).
      side='first' -> earliest crossing (used for T75 / T95)
      side='last'  -> latest   crossing (used for T05 / T25)

    The number of crossings is printed because a fine cumulative grid makes the curve
    noisy: many crossings of the same level mean the curve wanders around it, and the
    chosen first / last crossing is then sensitive to Poisson fluctuations.
    """
    crossings = np.where(np.diff(np.sign(cumsum - level)))[0]
    if len(crossings) == 0:
        raise ValueError(f"No crossing found for {label} (level={level:.3f}); "
                         f"cumulative curve range = [{np.min(cumsum):.3f}, {np.max(cumsum):.3f}].")
    idx = crossings[0] if side == 'first' else crossings[-1]
    t_cross = (idx + 1) * grid_bin + grid_origin
    print(f"[crossing] {label}: level={level:9.3f}, {len(crossings)} crossing(s), "
          f"taking the {side} one -> t={t_cross:.4f} s")
    return t_cross
#====================

### main code ###

# ============================================================
# Step 1: Load data
# ============================================================
real_grb_info = pd.read_csv(f'./1.input/real_grb_info_{test_fluence}_{grb_theta}_{grb_phi}_{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}.csv')
lightcurve = pd.read_csv(f'./1.input/lightcurve_{test_fluence}_{grb_theta}_{grb_phi}_{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}.csv')
satellite_attitude = pd.read_csv(f'./1.input/satellite_attitude_{test_fluence}_{grb_theta}_{grb_phi}_{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}.csv')

# Quantities derived from the input
utc = datetime.strptime(real_grb_info['UTC'][0], '%Y_%m_%d_%H_%M_%S.%f')
real_total_duration = np.max(lightcurve['Time'])

# ============================================================
# Step 2: Split events by detector and build the N / P sets
# ============================================================
sensor_data = []
sensor_energy = []

lightcurve_grouped = lightcurve.groupby('Detector')
for sensor in range(8):
    group = lightcurve_grouped.get_group(sensor+1)
    raw_time = np.array(group['Time'])
    raw_energy = np.array(group['Energy'])
    sensor_data.append(raw_time)  # 'NN', 'NP', 'NT', 'NB', 'PN', 'PP', 'PT', 'PB'
    sensor_energy.append(raw_energy)
sensor_data.append(np.concatenate((sensor_data[0], sensor_data[1], sensor_data[2], sensor_data[3]))) # 'N' set
sensor_data.append(np.concatenate((sensor_data[4], sensor_data[5], sensor_data[6], sensor_data[7]))) # 'P' set
sensor_energy.append(np.concatenate((sensor_energy[0], sensor_energy[1], sensor_energy[2], sensor_energy[3])))  # 'N' set
sensor_energy.append(np.concatenate((sensor_energy[4], sensor_energy[5], sensor_energy[6], sensor_energy[7])))  # 'P' set

# Event times restricted to the main energy band. sensor_data / sensor_energy keep the
# full energy range because the per-energy-bin analysis extends above main_energy_band.
e_main_lo, e_main_hi = main_energy_band
sensor_data_main = [
    sensor_data[i][(sensor_energy[i] >= e_main_lo) & (sensor_energy[i] < e_main_hi)]
    for i in range(10)
    ]
print(f'Main energy band = [{int(e_main_lo)}, {int(e_main_hi)}) keV: '
      f'{len(sensor_data_main[8]) + len(sensor_data_main[9])} of '
      f'{len(sensor_data[8]) + len(sensor_data[9])} events retained.')

# ============================================================
# Step 3: Trigger search (main energy band only)
#
# 2 shifts x len(bin_size_list) bin sizes x 10 sensors, each with its own iterative
# 2nd-order background fit. Only the extreme trigger edges (t_start / t_end) are
# carried forward; the per-combination backgrounds are not reused downstream.
# ============================================================
print('Finding trigger...')
# trigger_info columns: [trigger_bin_left_edge, bin_size, sensor_idx, is_shift]
trigger_info = np.empty(shape=[0, 4])
for is_shift in range(2):
    for bin_size in bin_size_list:
        shifter = is_shift * 0.5 * bin_size    # half-bin shift for the second pass
        for data_idx in range(len(sensor_data_main)):
            bin_edges = np.arange(shifter, real_total_duration + bin_size, bin_size)
            hist, bin_edges = np.histogram(sensor_data_main[data_idx], bins=bin_edges, density=False)
            x_full = bin_edges[:-1]   # left edges; length always matches hist
            combo_label = f"shift={is_shift} bin_size={bin_size} sensor={sensor_list[data_idx]}(idx={data_idx})"
            background, threshold, converged_mask = iterative_bkg_fit(
                x_full, hist, real_total_duration, bin_size, label=combo_label, verbose=False)

            trigger_time_idx = np.nonzero(hist > threshold)[0]
            trigger_time = x_full[trigger_time_idx]
            if len(trigger_time) != 0:
                trigger_info_temp = (np.vstack((trigger_time,
                                                bin_size * np.ones(len(trigger_time)),
                                                (data_idx) * np.ones(len(trigger_time)).astype(int),
                                                is_shift * np.ones(len(trigger_time)).astype(int)))).T
                trigger_info = np.concatenate((trigger_info, trigger_info_temp), axis=0)

if len(trigger_info) == 0:
    raise RuntimeError("No trigger found in any (shift, bin_size, sensor) combination.")

# t_start = earliest LEFT  edge among all triggering bins
# t_end   = latest   RIGHT edge among all triggering bins (computed with each row's own
#           bin_size, so a wide bin that extends further right wins even if it starts earlier)
t_start_raw = float(np.min(trigger_info[:, 0]))
t_end_raw   = float(np.max(trigger_info[:, 0] + trigger_info[:, 1]))
min_trigger_time_bin = float(np.min(trigger_info[:, 1]))   # smallest bin size that triggered

# Round both edges UP to the next multiple of bkg_bin_size (a value already on the grid
# is left unchanged), so that every downstream window boundary sits exactly on the
# background-fitting grid.
t_start = float(np.ceil(t_start_raw / bkg_bin_size) * bkg_bin_size)
t_end   = float(np.ceil(t_end_raw   / bkg_bin_size) * bkg_bin_size)

print("\n========== Trigger summary ==========")
print(f"  energy band used                             = [{int(e_main_lo)}, {int(e_main_hi)}) keV")
print(f"  number of triggering bins (all combinations) = {len(trigger_info)}")
print(f"  smallest triggering bin size                 = {min_trigger_time_bin} s")
print(f"  t_start (raw / snapped to {bkg_bin_size} s grid) = {t_start_raw:.4f} / {t_start:.4f} s")
print(f"  t_end   (raw / snapped to {bkg_bin_size} s grid) = {t_end_raw:.4f} / {t_end:.4f} s")
print(f"  ground-truth GRB region                      = "
      f"[{real_grb_info['GRB Start'][0]:.4f}, {real_grb_info['GRB End'][0]:.4f}] s")
print("=====================================\n")

# ============================================================
# Step 4: Background level per detector, for the main energy band and for each energy bin
#
# One common bkg_bin_size grid spans the whole observation, with the burst region
# [t_start - bkg_exclude_backward, t_end + bkg_exclude_forward] removed. The removed
# bins are NOT stitched together: the surviving pre- and post-burst bins keep their
# real times, and a single 2nd-order polynomial is fitted across the gap.
#
# The per-energy-bin fits do not depend on T90 at all (the mask comes only from
# t_start / t_end), so they are done here in the same loop as the main-band fits and
# simply evaluated / integrated later, once T90 is known.
# ============================================================
# Drop the final incomplete bin so that a partially-filled bin cannot drag the fit down.
n_bkg_bins = int(np.floor(real_total_duration / bkg_bin_size))
bkg_bin_edges = np.arange(n_bkg_bins + 1) * bkg_bin_size
bkg_bin_left  = bkg_bin_edges[:-1]
bkg_bin_mid   = bkg_bin_left + 0.5 * bkg_bin_size

# Burst window: [t_start - bkg_exclude_backward, t_end + bkg_exclude_forward].
# It is used twice -- it is the region masked out of the background fit here, and the
# region over which the N / P source counts are compared in Step 5.
burst_window_lo = max(0.0, t_start - bkg_exclude_backward)
burst_window_hi = min(bkg_bin_edges[-1], t_end + bkg_exclude_forward)
# Both boundaries already lie on the bkg grid, so a left-edge comparison is exact.
bkg_fit_mask = (bkg_bin_left < burst_window_lo) | (bkg_bin_left >= burst_window_hi)

print("========== Background fitting setup ==========")
print(f"  bkg_bin_size            = {bkg_bin_size} s")
print(f"  full grid               = [0, {bkg_bin_edges[-1]:.1f}] s -> {n_bkg_bins} bins "
      f"(dropped {real_total_duration - bkg_bin_edges[-1]:.4f} s of incomplete tail)")
print(f"  burst window (excluded)  = [{burst_window_lo:.1f}, {burst_window_hi:.1f}] s")
print(f"  bins used for fitting   = {int(np.sum(bkg_fit_mask))} / {n_bkg_bins} "
      f"({int(np.sum(bkg_bin_left < burst_window_lo))} before + "
      f"{int(np.sum(bkg_bin_left >= burst_window_hi))} after the burst)")
print("==============================================\n")

if np.sum(bkg_bin_left < burst_window_lo) < 3 or np.sum(bkg_bin_left >= burst_window_hi) < 3:
    print("[WARNING] Very few background bins on one side of the burst; the quadratic "
          "background may be poorly constrained there.")

bkg_rate_func_main = []       # [10] main-band rate functions (8 detectors + N / P sets)
bkg_rate_func_ebin = {}       # key: (sensor_idx, ebin_idx) -> rate function
bkg_hist_main = []            # [8]  main-band histograms on the bkg grid, kept for the diagnostic plot

for sensor_idx in range(8):
    # ---- main energy band fit ----
    hist_bkg, _ = np.histogram(sensor_data_main[sensor_idx], bins=bkg_bin_edges, density=False)
    bkg_hist_main.append(hist_bkg)
    rate_func = fit_bkg_rate_model(bkg_bin_mid[bkg_fit_mask], hist_bkg[bkg_fit_mask], bkg_bin_size)
    bkg_rate_func_main.append(rate_func)

    fitted = rate_func(bkg_bin_mid[bkg_fit_mask]) * bkg_bin_size
    resid = hist_bkg[bkg_fit_mask] - fitted
    print(f"[Step 4] sensor={sensor_list[sensor_idx]}(idx={sensor_idx}) "
          f"({int(e_main_lo)}-{int(e_main_hi)}keV): "
          f"mean counts/{bkg_bin_size}s bin={np.mean(hist_bkg[bkg_fit_mask]):.2f}, "
          f"fitted rate at t_start/t_end = {rate_func(t_start)[0]:.3f} / {rate_func(t_end)[0]:.3f} counts/s, "
          f"residual RMS={np.sqrt(np.mean(resid**2)):.3f} "
          f"(Poisson expectation ~{np.sqrt(np.mean(hist_bkg[bkg_fit_mask])):.3f})")

    # ---- per-energy-bin fits ----
    for ebin_idx in range(n_energy_bins):
        e_lo, e_hi = energy_band_list[ebin_idx]
        energy_mask = (sensor_energy[sensor_idx] >= e_lo) & (sensor_energy[sensor_idx] < e_hi)
        hist_e, _ = np.histogram(sensor_data[sensor_idx][energy_mask], bins=bkg_bin_edges, density=False)
        bkg_rate_func_ebin[(sensor_idx, ebin_idx)] = fit_bkg_rate_model(
            bkg_bin_mid[bkg_fit_mask], hist_e[bkg_fit_mask], bkg_bin_size)

# N set (detectors 0-3) and P set (detectors 4-7)
bkg_rate_func_main.append(sum_rate_models([bkg_rate_func_main[i] for i in range(0, 4)]))   # idx 8 -> 'N'
bkg_rate_func_main.append(sum_rate_models([bkg_rate_func_main[i] for i in range(4, 8)]))   # idx 9 -> 'P'

# ------------------------------------------------------------
# Output: 2nd-order background coefficients of the 10 main-band fits (8 detectors + N / P)
#   r(t) = c0 + c1*t + c2*t^2 [counts/s], t = absolute simulation time [s]
#   (the light-curve / cumulative plots use t - first_trigger_time on the x-axis,
#    with first_trigger_time = t_start_raw)
# ------------------------------------------------------------
bkg_coef_output = pd.DataFrame({
    'Sensor': sensor_list,
    'Energy Band [keV]': [f'{int(e_main_lo)}-{int(e_main_hi)}'] * len(sensor_list),
    'c0 [counts/s]':   [f.coef[0] for f in bkg_rate_func_main],
    'c1 [counts/s^2]': [f.coef[1] for f in bkg_rate_func_main],
    'c2 [counts/s^3]': [f.coef[2] for f in bkg_rate_func_main],
    'Rate at t_start [counts/s]': [f(t_start)[0] for f in bkg_rate_func_main],
    'Rate at t_end [counts/s]':   [f(t_end)[0] for f in bkg_rate_func_main],
    'Bkg Bin Size [s]': bkg_bin_size,
    'Excluded From [s]': burst_window_lo,
    'Excluded To [s]': burst_window_hi,
    'first_trigger_time [s]': t_start_raw,
    })
bkg_coef_output.to_csv(f'./2.trigger/bkgcoef_{test_fluence}_bkgBin_{bkg_bin_size}s_{grb_theta}_{grb_phi}_{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}_{suffix_for_output}.csv', index=False)

# Sanity check: polynomial rebuilt from the coefficients (then clipped) vs. the actual rate function
t_chk = np.linspace(0, bkg_bin_edges[-1], 500)
for idx, f in enumerate(bkg_rate_func_main):
    poly = np.clip(np.polyval(f.coef[::-1], t_chk), 0, None)
    print(f"[bkg coef] {sensor_list[idx]:>2}: c0={f.coef[0]:.4e}, c1={f.coef[1]:.4e}, c2={f.coef[2]:.4e}, "
          f"max|poly - rate_func| = {np.max(np.abs(poly - f(t_chk))):.2e} counts/s")
print("Saved background coefficient CSV.\n")

# ------------------------------------------------------------
# Diagnostic figure: per-detector light curve on the bkg grid, masked region (shaded)
# and fitted quadratic (dashed)
# ------------------------------------------------------------
fig_bkg, ax_bkg = plt.subplots(2, 4, figsize=(14, 6), sharex=True)
t_dense = np.linspace(0, bkg_bin_edges[-1], 2000)
for sensor_idx in range(8):
    ax = ax_bkg[sensor_idx // 4, sensor_idx % 4]
    ax.step(bkg_bin_left, bkg_hist_main[sensor_idx] / bkg_bin_size, where='post',
            color='#99ccff' if sensor_idx < 4 else '#ff9999', linewidth=0.8, zorder=1)
    ax.axvspan(burst_window_lo, burst_window_hi, facecolor='gray', alpha=0.25, zorder=0)
    ax.plot(t_dense, bkg_rate_func_main[sensor_idx](t_dense),
            color='black', linestyle='--', linewidth=1.2, zorder=2)
    ax.text(0.5, 0.92, sensor_list[sensor_idx], transform=ax.transAxes,
            ha='center', va='center', fontweight='bold', fontsize=10, zorder=3)
    ax.tick_params(axis='both', which='major', labelsize=9)
fig_bkg.supxlabel('Time [s]', fontsize=10)
fig_bkg.supylabel('Count Rate [#/s]', fontsize=10)
fig_bkg.suptitle(f'Background fit, {int(e_main_lo)}-{int(e_main_hi)} keV '
                 f'({bkg_bin_size} s bins, masked region shaded)', fontsize=11)
fig_bkg.tight_layout()
fig_bkg.savefig(f'./2.trigger/bkgfit_{test_fluence}_bkgBin_{bkg_bin_size}s_{grb_theta}_{grb_phi}_{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}_{suffix_for_output}.png', dpi=400)
plt.close(fig_bkg)

#%%
# ============================================================
# Step 4b: Multi-panel light curve plots
#
# Background / threshold lines come from the Step 4 background model (evaluated as a
# continuous rate and rescaled to each panel's bin size), so the curves shown are the
# ones that actually drive the final counts.
# ============================================================
if min_trigger_time_bin >= 0.1:
    plot_bin_list = [min_trigger_time_bin, cumulative_bin_size ]
else:
    plot_bin_list = [min_trigger_time_bin, 0.1, cumulative_bin_size ]

first_trigger_time = t_start_raw   # t = 0 reference on every plot

for bin_size in plot_bin_list:
    bin_edges_full = np.arange(0, real_total_duration + bin_size, bin_size)

    # Plotting time window
    window_front_plot = t_start - trigger_backward_time
    window_back_plot  = t_end + trigger_forward_time
    sensor_data_for_plot = [
        sensor_data_main[i][
            np.logical_and(sensor_data_main[i] >= window_front_plot,
                           sensor_data_main[i] <= window_back_plot)
            ] for i in range(10)
        ]

    # Common y-axis range, derived from the SAME bins that are actually plotted
    plot_hist_list = []
    for plot_order in plot_order_list:
        hist_plot, _ = np.histogram(sensor_data_for_plot[plot_order], bins=bin_edges_full, density=False)
        plot_hist_list.append(hist_plot / bin_size)

    single_indices = [0, 1, 2, 3, 5, 6, 7, 8]           # 8 individual detectors (positions in plot_order_list)
    set_indices    = [4, 9]                              # N / P combined sets
    plot_max_single_sensor = max(np.max(plot_hist_list[i]) for i in single_indices)
    plot_max_sensor_set    = max(np.max(plot_hist_list[i]) for i in set_indices)

    # Draw the figure
    fig1, ax1 = plt.subplots(2, 5, figsize=(10, 5))
    for plot_idx, plot_order in enumerate(plot_order_list):

        ax = plot_axs[plot_idx]

        # Shade the ground-truth GRB region
        ax1[ax[0], ax[1]].axvspan(real_grb_info['GRB Start'][0] - first_trigger_time,
                                  real_grb_info['GRB End'][0] - first_trigger_time,
                                  facecolor='gray', alpha=0.1, zorder=0)

        # Light curve
        #   t = 0         -> earliest trigger time among all combinations (t_start_raw)
        #   gray area     -> ground-truth GRB region
        #   dashed line   -> Step 4 background
        #   dotted line   -> Poisson threshold on that background
        hist, bin_edges = np.histogram(sensor_data_for_plot[plot_order], bins=bin_edges_full, density=False)
        hist = np.append(hist, hist[-1]) # repeat the last value so len(hist) == len(bin_edges)
        ax1[ax[0], ax[1]].step(bin_edges - first_trigger_time, hist/bin_size, where='post',
                               color=plot_color_list[plot_idx], linewidth=1, zorder=1) # hist/bin_size = count rate [#/s]

        bin_mid = bin_edges_full[:-1] + 0.5 * bin_size
        bkg_rate = bkg_rate_func_main[plot_order](bin_mid)          # counts/s
        bkg_counts = bkg_rate * bin_size                            # counts per panel bin
        threshold = poisson.ppf(1 - 0.001/(real_total_duration/bin_size), bkg_counts)
        ax1[ax[0], ax[1]].plot(bin_edges_full[:-1] - first_trigger_time, bkg_rate,
                               linestyle='--', color='black', linewidth=1, zorder=2)
        ax1[ax[0], ax[1]].plot(bin_edges_full[:-1] - first_trigger_time, threshold/bin_size,
                               linestyle=':', color='black', linewidth=1, zorder=2)

        # x-axis range
        ax1[ax[0], ax[1]].set_xlim([window_front_plot - first_trigger_time,
                                    window_back_plot - first_trigger_time])

        # One common y-axis for the 8 individual detectors,
        # and another for the N / P combined sets.
        if plot_idx != 4 and plot_idx != 9:
            y_max = plot_max_single_sensor
        else:
            y_max = plot_max_sensor_set
        if y_max == 0:
            y_max = 1
        ax1[ax[0], ax[1]].set_ylim(0, y_max + 0.15 * y_max)   # 15 % headroom, always starting from zero

        # Tick labels
        ax1[ax[0], ax[1]].tick_params(axis='both', which='major', labelsize=10)
        if ax[0] == 0:
            ax1[ax[0], ax[1]].set_xticklabels([])

        # Detector name
        ax1[ax[0], ax[1]].text(0.2, 0.9,
                               f'{sensor_list[plot_order]}', color='black', fontweight='bold', fontsize=10,
                               horizontalalignment='center', verticalalignment='center',
                               transform=ax1[ax[0], ax[1]].transAxes, zorder=3)

    # Save the figure
    fig1.supxlabel('Time [s]', fontsize=10)
    fig1.supylabel('Count Rate [#/s]', fontsize=10)
    fig1.tight_layout()
    fig1.savefig(f'./2.trigger/lightcurve_{test_fluence}_bin_{bin_size}s_{grb_theta}_{grb_phi}_{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}_{suffix_for_output}.png', dpi=400)
    plt.close(fig1)

#%%
# ============================================================
# Step 5: Cumulative light curve -> T50 / T90
# ============================================================
# Select the unit (N or P) with the higher source count inside the burst window
# [t_start - bkg_exclude_backward, t_end + bkg_exclude_forward], using the Step 4
# background. This is a background-subtracted comparison restricted to the burst,
# rather than a full-duration sum.
np_unit_indices = {'N': 8, 'P': 9}
np_total_src_count = {}
for unit_label, unit_idx in np_unit_indices.items():
    n_obs = int(np.sum((sensor_data_main[unit_idx] >= burst_window_lo) & (sensor_data_main[unit_idx] < burst_window_hi)))
    n_bkg = integrate_rate(bkg_rate_func_main[unit_idx], burst_window_lo, burst_window_hi)
    np_total_src_count[unit_label] = n_obs - n_bkg
    print(f'[Step 5] unit {unit_label}: observed={n_obs}, background={n_bkg:.2f}, '
          f'source={np_total_src_count[unit_label]:.2f} counts in [{burst_window_lo:.1f}, {burst_window_hi:.1f}] s')

selected_unit_label = max(np_total_src_count, key=np_total_src_count.get)
selected_unit_idx   = np_unit_indices[selected_unit_label]
print(f'Selected unit for cumulative lightcurve: {selected_unit_label}')

# Cumulative window, anchored on the snapped trigger edges so that it starts on the bkg grid
window_front = max(0.0, t_start - trigger_backward_time)
window_back  = min(bkg_bin_edges[-1], t_end + trigger_forward_time)
n_cum_bins   = int(round((window_back - window_front) / cumulative_bin_size))
cum_bin_edges = window_front + np.arange(n_cum_bins + 1) * cumulative_bin_size
cum_bin_left  = cum_bin_edges[:-1]
cum_bin_mid   = cum_bin_left + 0.5 * cumulative_bin_size

# Counts and background of the selected unit's four detectors are summed directly.
hist_cum, _ = np.histogram(sensor_data_main[selected_unit_idx], bins=cum_bin_edges, density=False)
bkg_cum = bkg_rate_func_main[selected_unit_idx](cum_bin_mid) * cumulative_bin_size
hist_src = hist_cum - bkg_cum

# No zero-point correction: the background is fitted on burst-free data, so the
# cumulative curve should already start flat around zero.
hist_src_cumsum = np.cumsum(hist_src)

# Diagnostics: residual zero point (pre-burst plateau) and total flux (post-burst plateau)
n_pre_bins = int(round(trigger_backward_time / cumulative_bin_size))
zero_point_residual = float(np.mean(hist_src_cumsum[:n_pre_bins])) if n_pre_bins > 0 else np.nan
total_flux = float(np.mean(
    hist_src_cumsum[int(len(hist_src_cumsum) - (trigger_forward_time - trigger_forward_gap)/cumulative_bin_size):]))

print("\n========== Cumulative light curve ==========")
print(f"  unit                    = {selected_unit_label} (idx={selected_unit_idx})")
print(f"  energy band             = [{int(e_main_lo)}, {int(e_main_hi)}) keV")
print(f"  cumulative_bin_size     = {cumulative_bin_size} s")
print(f"  window                  = [{window_front:.1f}, {window_back:.1f}] s ({n_cum_bins} bins)")
print(f"  residual zero point     = {zero_point_residual:.3f} counts "
      f"(mean cumsum over the first {trigger_backward_time} s; should be ~0 -- NOT subtracted)")
print(f"  total_flux              = {total_flux:.3f} counts "
      f"(mean cumsum over the last {trigger_forward_time - trigger_forward_gap} s)")
if not np.isnan(zero_point_residual) and total_flux != 0:
    print(f"  |zero point| / total_flux = {abs(zero_point_residual/total_flux):.4f}")
print("============================================\n")

# GRB duration (all times are quantised onto the cumulative grid)
T25 = find_crossing_time(hist_src_cumsum, total_flux * 0.25, window_front, cumulative_bin_size, side='last',  label='T25')
T75 = find_crossing_time(hist_src_cumsum, total_flux * 0.75, window_front, cumulative_bin_size, side='first', label='T75')
T50 = T75 - T25
T05 = find_crossing_time(hist_src_cumsum, total_flux * 0.05, window_front, cumulative_bin_size, side='last',  label='T05')
T95 = find_crossing_time(hist_src_cumsum, total_flux * 0.95, window_front, cumulative_bin_size, side='first', label='T95')
T90 = T95 - T05

print(f"[Step 5] T05={T05:.3f} s, T25={T25:.3f} s, T75={T75:.3f} s, T95={T95:.3f} s")
print(f"[Step 5] T50={T50:.3f} s, T90={T90:.3f} s "
      f"(resolution limited to {cumulative_bin_size} s by cumulative_bin_size)\n")

# Mark the GRB duration on the cumulative light curve (times relative to first_trigger_time)
T05_to_trigger = T05 - first_trigger_time
T25_to_trigger = T25 - first_trigger_time
T75_to_trigger = T75 - first_trigger_time
T95_to_trigger = T95 - first_trigger_time

fig = plt.figure()
plt.step(cum_bin_left - first_trigger_time, hist_src_cumsum, where='post', zorder=1)
for level in [0.0, 0.05, 0.25, 0.75, 0.95, 1.0]:
    plt.hlines(y=total_flux * level, xmin=window_front-first_trigger_time, xmax=window_back-first_trigger_time,
               color='gray', linestyles=':', zorder=2)
plt.vlines(x=T05_to_trigger, ymin=0, ymax=np.max(hist_src_cumsum), color='r', linestyles='--', zorder=4)
plt.vlines(x=T25_to_trigger, ymin=0, ymax=np.max(hist_src_cumsum), color='b', linestyles='--', zorder=3)
plt.vlines(x=T75_to_trigger, ymin=0, ymax=np.max(hist_src_cumsum), color='b', linestyles='--', zorder=3)
plt.vlines(x=T95_to_trigger, ymin=0, ymax=np.max(hist_src_cumsum), color='r', linestyles='--', zorder=4)

# Shade the ground-truth GRB region for comparison
plt.axvspan(real_grb_info['GRB Start'][0] - first_trigger_time,
            real_grb_info['GRB End'][0] - first_trigger_time,
            facecolor='gray', alpha=0.1, zorder=0)

plt.xlabel('Time [s]')
plt.ylabel('Accumulative Count [#]')
fig.tight_layout()
fig.savefig(f'./2.trigger/accumulative_{test_fluence}_cumBin_{cumulative_bin_size}s_unit_{sensor_list[selected_unit_idx]}_{grb_theta}_{grb_phi}_{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}_{suffix_for_output}.png', dpi=400)
plt.close(fig)

#%%
# ============================================================
# Step 6: Source / background counts inside T90, per detector and energy band
#
#   src = (photons actually recorded in [T05, T95)) - (integral of the fitted background rate)
#   bkg = (integral of the fitted background rate)
#
# Counting events directly and integrating the rate means neither quantity depends on
# any histogram grid, so the numbers stay correct even when T05 / T95 fall inside a
# background-fitting bin (which they will whenever cumulative_bin_size < bkg_bin_size).
# Both values are clipped at 0 before being stored.
# ============================================================
main_bkg_count_list = []      # [8] main energy band
main_src_count_list = []
sensor_bkg_count_list = []    # [8][n_energy_bins]
sensor_src_count_list = []
for sensor_idx in range(8):
    # ---- main energy band ----
    t_main = sensor_data_main[sensor_idx]
    n_obs = int(np.sum((t_main >= T05) & (t_main < T95)))
    bkg_val = integrate_rate(bkg_rate_func_main[sensor_idx], T05, T95)
    main_bkg_count_list.append(max(bkg_val, 0))            # ensure non-negative count
    main_src_count_list.append(max(n_obs - bkg_val, 0))    # ensure non-negative count

    # ---- per energy bin ----
    bkg_counts_per_ebin = []
    src_counts_per_ebin = []
    for ebin_idx in range(n_energy_bins):
        e_lo, e_hi = energy_band_list[ebin_idx]
        energy_mask = (sensor_energy[sensor_idx] >= e_lo) & (sensor_energy[sensor_idx] < e_hi)
        t_in_band = sensor_data[sensor_idx][energy_mask]

        n_obs = int(np.sum((t_in_band >= T05) & (t_in_band < T95)))
        bkg_val = integrate_rate(bkg_rate_func_ebin[(sensor_idx, ebin_idx)], T05, T95)
        src_val = n_obs - bkg_val

        bkg_counts_per_ebin.append(max(bkg_val, 0))  # ensure non-negative count
        src_counts_per_ebin.append(max(src_val, 0))  # ensure non-negative count
    sensor_bkg_count_list.append(bkg_counts_per_ebin)
    sensor_src_count_list.append(src_counts_per_ebin)

print("\n========== T90 counts per sensor / energy band ==========")
print(f"  integration window = [T05, T95) = [{T05:.4f}, {T95:.4f}) s, T90={T90:.3f} s")
src_tot = sum(main_src_count_list)
bkg_tot = sum(main_bkg_count_list)
sig = src_tot / np.sqrt(bkg_tot) if bkg_tot > 0 else np.nan
print(f"  ({int(e_main_lo)}-{int(e_main_hi)}keV) [main]: all-detector SRC={src_tot:9.2f}, "
      f"BKG={bkg_tot:9.2f}, SRC/sqrt(BKG)={sig:6.2f}")
for ebin_idx in range(n_energy_bins):
    e_lo = int(energy_band_list[ebin_idx][0])
    e_hi = int(energy_band_list[ebin_idx][1])
    src_tot = sum(sensor_src_count_list[s][ebin_idx] for s in range(8))
    bkg_tot = sum(sensor_bkg_count_list[s][ebin_idx] for s in range(8))
    sig = src_tot / np.sqrt(bkg_tot) if bkg_tot > 0 else np.nan
    print(f"  ({e_lo}-{e_hi}keV)        : all-detector SRC={src_tot:9.2f}, "
          f"BKG={bkg_tot:9.2f}, SRC/sqrt(BKG)={sig:6.2f}")
print("=========================================================\n")

# Satellite attitude at the burst mid-time (T25 + T75) / 2, mimicking the real-data pipeline
satellite_attitude = pd.read_csv(f'./1.input/satellite_attitude_{test_fluence}_{grb_theta}_{grb_phi}_{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}.csv')
trigger_mid_time     = (T25 + T75)/2
trigger_mid_time_idx = (np.abs(satellite_attitude['Time'] - trigger_mid_time)).argmin()
Qw   = satellite_attitude['Qw'][trigger_mid_time_idx]
Qx   = satellite_attitude['Qx'][trigger_mid_time_idx]
Qy   = satellite_attitude['Qy'][trigger_mid_time_idx]
Qz   = satellite_attitude['Qz'][trigger_mid_time_idx]
ECIx = satellite_attitude['ECIx'][trigger_mid_time_idx]
ECIy = satellite_attitude['ECIy'][trigger_mid_time_idx]
ECIz = satellite_attitude['ECIz'][trigger_mid_time_idx]

# ------------------------------------------------------------
# Save trigger output
# Column order: main-band SRC -> main-band BKG -> per-energy-bin SRC -> per-energy-bin BKG.
# The main band comes first because it is the default reported quantity.
# ------------------------------------------------------------
src_bkg_dict = {}
sensor_names = ['NN', 'NP', 'NT', 'NB', 'PN', 'PP', 'PT', 'PB']
for sensor_idx, name in enumerate(sensor_names):
    src_bkg_dict[f'{name} SRC Count ({int(e_main_lo)}-{int(e_main_hi)}keV)'] = [main_src_count_list[sensor_idx]]
for sensor_idx, name in enumerate(sensor_names):
    src_bkg_dict[f'{name} BKG Count ({int(e_main_lo)}-{int(e_main_hi)}keV)'] = [main_bkg_count_list[sensor_idx]]
for sensor_idx, name in enumerate(sensor_names):
    for ebin_idx in range(n_energy_bins):
        e_lo = int(energy_band_list[ebin_idx][0])
        e_hi = int(energy_band_list[ebin_idx][1])
        src_bkg_dict[f'{name} SRC Count ({e_lo}-{e_hi}keV)'] = [sensor_src_count_list[sensor_idx][ebin_idx]]
for sensor_idx, name in enumerate(sensor_names):
    for ebin_idx in range(n_energy_bins):
        e_lo = int(energy_band_list[ebin_idx][0])
        e_hi = int(energy_band_list[ebin_idx][1])
        src_bkg_dict[f'{name} BKG Count ({e_lo}-{e_hi}keV)'] = [sensor_bkg_count_list[sensor_idx][ebin_idx]]

trigger_output = pd.DataFrame({
    'Trigger UTC': [real_grb_info['UTC'][0]],
    'Trigger Min Time Bin': [min_trigger_time_bin],
    'T50': [round(T50, 3)],
    'T90': [round(T90, 3)],
    **src_bkg_dict,
    'Qw': [Qw], 'Qx': [Qx], 'Qy': [Qy], 'Qz': [Qz],
    'ECIx': [ECIx], 'ECIy': [ECIy], 'ECIz': [ECIz],
    })
trigger_output.to_csv(f'./2.trigger/trigger_output_{test_fluence}_{grb_theta}_{grb_phi}_{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}_{suffix_for_output}.csv', index=False)
print(f"Saved trigger output CSV ({trigger_output.shape[1]} columns).")
#====================

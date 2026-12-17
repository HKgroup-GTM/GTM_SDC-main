#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# Version: 2026/9/13 (modified)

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

# Select whether the input is self-defined or from effective area table
is_self_defined_simulated_GRB = True    # False: from effective area table

# Select a spectrum type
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
    # Define GRB property parameters
    table_number = None
    spectrum_type = 'self-defined'

# GRB properties
test_fluence = 4e-6 # erg/cm^2

grb_theta = 135 # deg, in mass-model coordinate
grb_phi   = 300 # deg, in mass-model coordinate

# GT attributes
GT_alpha = '-0p5'
GT_E_peak = 100

# Suffix
suffix_for_output = '6bins_for_thesis_appendix_debug'

# Time properties
bin_size_list = [0.001, 0.002, 0.005 ,0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10] # s
trigger_backward_time = 30 # s
trigger_forward_time  = 30 # s
trigger_forward_gap   = 10 # s

# Setup for plot
plot_order_list = [6, 7, 5, 4, 9, # 'PT', 'PB', 'PP', 'PN', 'P'
                   2, 3, 1, 0, 8] # 'NT', 'NB', 'NP', 'NN', 'N'   
plot_axs = list(product([0, 1], [0, 1, 2, 3, 4]))   
plot_color_list = ['#ff9999', '#ff9999', '#ff9999', '#ff9999', '#ff6666',
                   '#99ccff', '#99ccff', '#99ccff', '#99ccff', '#6699ff',]  
sensor_list = ['NN', 'NP', 'NT', 'NB', 'PN', 'PP', 'PT', 'PB', 'N', 'P']

# Energy bins setting
#energy_bins = np.linspace(50, 500, 10)  # 9 bins: [50,100), [100,150), ..., [450,500]
energy_bins = np.array([50, 100, 150, 200, 250, 350, 500])  # 6 bins: [50,100), [100,150), [150,200), [200,250), [250,350), [350,500)
n_energy_bins = len(energy_bins) - 1    # = 6

# Extra (overlapping) reference energy bands, appended AFTER the regular bins in the
# output CSV. These are not part of the regular non-overlapping binning; they are
# computed the same way (independent iterative background fit per band) purely for
# reference / cross-checking.
extra_energy_band_list = [(50, 300)]

# Full list of energy bands actually processed in Step 6:
# indices [0, n_energy_bins)              -> regular bins from energy_bins
# indices [n_energy_bins, n_energy_bands) -> extra reference bands
energy_band_list = [(energy_bins[i], energy_bins[i + 1]) for i in range(n_energy_bins)] \
                   + list(extra_energy_band_list)
n_energy_bands = len(energy_band_list)
#====================

### function ###
def fit_bkg(input_x, input_y, output_x):
    # 檢查輸入是否為空
    if len(input_x) == 0 or len(output_x) == 0:
        print(f"Warning: Empty array! input_x len={len(input_x)}, output_x len={len(output_x)}")
        return np.array([])
    
    # Preprocess data x & y to standard distribution
    scaler_x, scaler_y = StandardScaler(), StandardScaler()
    train_x = scaler_x.fit_transform(input_x[..., None]) # [..., None] = .reshape(-1, 1) to match shape
    train_y = scaler_y.fit_transform(input_y[..., None])
    # Fit model
    model = make_pipeline(PolynomialFeatures(2), LinearRegression())
    model.fit(train_x, train_y.ravel())
    # Predict
    Predictions = scaler_y.inverse_transform(
        model.predict(scaler_x.transform(output_x[..., None])).reshape(-1, 1)
    )
    return Predictions.flatten()

def iterative_bkg_fit(x_full, hist_full, real_total_duration, bin_size, label="", max_iter=50, verbose=True):
    """
    Iteratively fit background:
    1. Fit background/threshold using currently-included bins.
    2. Drop (from the fitting sample only) any bin where count > threshold.
    3. Repeat until no additional bin is dropped (converged), or max_iter reached.
    Returns the converged background, threshold, and the final mask
    (True = bin used in the final background fit, False = bin excluded as a trigger/source bin),
    all defined over x_full / hist_full.
    """
    mask = np.ones(len(hist_full), dtype=bool)
    background = None
    threshold = None
    first_background = None   # guard against the early-break path below
    used_constant_bkg = None  # True if the final fit fell back to a flat (mean) background
    final_fit_mean = np.nan   # mean counts/bin of the bins actually used in the final fit
    for iteration in range(1, max_iter + 1):
        x_fit = x_full[mask]
        y_fit = hist_full[mask]
        if len(y_fit) == 0:
            # No bins left to fit background with; fall back to the previous iteration's result
            print(f"[iterative_bkg_fit] {label}: WARNING - ran out of bins to fit at iteration "
                  f"{iteration}; using last valid background/mask.")
            break
        fit_mean = np.mean(y_fit)
        final_fit_mean = float(fit_mean)
        if fit_mean > 3: # bigger time bin, can fit bkg
            background = fit_bkg(x_fit, y_fit, x_full)
            used_constant_bkg = False
        else: # smaller time bin, can't fit bkg
            background = np.ones(len(hist_full)) * fit_mean
            used_constant_bkg = True
        # Debug
        if iteration == 1:
            first_background = background.copy()

        threshold = poisson.ppf(1 - 0.001/(real_total_duration/bin_size), background)
        exceed = hist_full > threshold
        new_mask = ~exceed
        n_excluded_this_iter = int(np.sum(mask & ~new_mask))  # newly excluded relative to previous mask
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
    #return background, threshold, mask
    return background, threshold, mask, first_background, used_constant_bkg, final_fit_mean
#====================

### main code ###

# Load data
real_grb_info = pd.read_csv(f'./1.input/real_grb_info_{test_fluence}_{grb_theta}_{grb_phi}_{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}.csv')
lightcurve = pd.read_csv(f'./1.input/lightcurve_{test_fluence}_{grb_theta}_{grb_phi}_{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}.csv')
satellite_attitude = pd.read_csv(f'./1.input/satellite_attitude_{test_fluence}_{grb_theta}_{grb_phi}_{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}.csv')

# Derive info from data
utc = datetime.strptime(real_grb_info['UTC'][0], '%Y_%m_%d_%H_%M_%S.%f')
real_total_duration = np.max(lightcurve['Time'])

# Extract data and combine module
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

# Create empty array to store trigger
# trigger_info columns: [trigger_time, bin_size, sensor_idx]  (R is no longer stored;
# trigger bins are defined directly by the converged background/threshold)
print('Finding trigger...')
trigger_info = np.empty(shape=[0, 4])
converged_bkg_store = {}   # key: (is_shift, bin_size, data_idx) -> converged background array
converged_mask_store = {}  # key: (is_shift, bin_size, data_idx) -> converged mask array (True=used in fit)
constant_bkg_store = {}    # key: (is_shift, bin_size, data_idx) -> True if flat (mean) background was used
fit_mean_store = {}        # key: (is_shift, bin_size, data_idx) -> mean counts/bin of the final fitting sample
for is_shift in range(2):
    for bin_size in bin_size_list:
        shifter = is_shift * 0.5 * bin_size
        for data_idx in range(len(sensor_data)):
            hist, bin_edges = np.histogram(sensor_data[data_idx], 
                                           bins=np.arange(shifter, real_total_duration+bin_size, bin_size), 
                                           density=False)
            x_full = np.arange(shifter, real_total_duration, bin_size)
            combo_label = f"shift={is_shift} bin_size={bin_size} sensor={sensor_list[data_idx]}(idx={data_idx})"
            # Debug: first_background
            background, threshold, converged_mask, first_background, used_constant_bkg, final_fit_mean = iterative_bkg_fit(
                x_full, hist, real_total_duration, bin_size, label=combo_label)

            if bin_size == 0.002 and data_idx == 9 and is_shift == 0:
                direct_background = fit_bkg(x_full, hist, x_full)
            
                print("\n========== Step 3 First Iteration Check ==========")
                print("max |first - direct| =",
                      np.max(np.abs(first_background - direct_background)))
            
                print("mean |first - direct| =",
                      np.mean(np.abs(first_background - direct_background)))
            
                print("allclose =",
                      np.allclose(first_background, direct_background))
            
                print("max |final - first| =",
                      np.max(np.abs(background - first_background)))
            
                print("mean |final - first| =",
                      np.mean(np.abs(background - first_background)))
            
                print("===================================================\n")
            # Store the converged background model and mask for both shifts, so Step 5/6
            # can later look up whichever shift's grid actually produced the trigger.
            converged_bkg_store[(is_shift, bin_size, data_idx)] = background
            converged_mask_store[(is_shift, bin_size, data_idx)] = converged_mask
            constant_bkg_store[(is_shift, bin_size, data_idx)] = used_constant_bkg
            fit_mean_store[(is_shift, bin_size, data_idx)] = final_fit_mean
            trigger_time_idx = np.nonzero(hist > threshold)[0]
            trigger_time = (trigger_time_idx + is_shift * 0.5) * bin_size
            if len(trigger_time) != 0:
                print('T:', trigger_time)
                trigger_info_temp = (np.vstack((trigger_time, 
                                                bin_size * np.ones(len(trigger_time)), 
                                                (data_idx) * np.ones(len(trigger_time)).astype(int),
                                                is_shift * np.ones(len(trigger_time)).astype(int)))).T
                trigger_info = np.concatenate((trigger_info, trigger_info_temp), axis=0) 

# ============================================================
# Debug: Step 3 background model summary
# Which (shift, bin_size, sensor) combinations fell back to a FLAT (mean) background
# because np.mean(y_fit) <= 3, instead of the 2nd-order polynomial fit?
# This matters because Step 4/5 reuse these stored backgrounds directly.
# ============================================================
print("\n========== Step 3 Background Model Summary ==========")
print("constant = np.mean(counts/bin) <= 3 -> flat background; otherwise 2nd-order polynomial")
n_const_total = sum(1 for v in constant_bkg_store.values() if v)
n_combo_total = len(constant_bkg_store)
print(f"Constant background used in {n_const_total} / {n_combo_total} (shift, bin_size, sensor) combinations.")
for bs in bin_size_list:
    keys_this_bs  = [k for k in constant_bkg_store if k[1] == bs]
    const_this_bs = [k for k in keys_this_bs if constant_bkg_store[k]]
    means_this_bs = [fit_mean_store[k] for k in keys_this_bs]
    mean_lo, mean_hi = np.min(means_this_bs), np.max(means_this_bs)
    if len(const_this_bs) == 0:
        tag = f"polynomial for all {len(keys_this_bs)}"
    elif len(const_this_bs) == len(keys_this_bs):
        tag = f"CONSTANT for all {len(keys_this_bs)}"
    else:
        names = sorted(set(f"shift{k[0]}-{sensor_list[k[2]]}" for k in const_this_bs))
        tag = f"CONSTANT for {len(const_this_bs)}/{len(keys_this_bs)} -> {', '.join(names)}"
    print(f"  bin_size={bs:<6g}: {tag}  (mean counts/bin range: {mean_lo:.3f} - {mean_hi:.3f})")
print("=====================================================\n")
#%%

# Plot min time bin, and maybe 0.1 s (if bright enough)
min_trigger_time_bin = np.min(trigger_info[:, 1])       # The smallest time bin with trigger

# Select the unit (N or P) with the higher total source count over the full duration.
# This is a single-pass (non-iterative) background fit, using min_trigger_time_bin,
# just to compare total source counts between the two unit sets. Moved up here (before
# the Step 4 plotting loop) so that the multi-panel lightcurve plots below can also use
# chosen_shift/chosen_shifter to stay consistent with the cumulative lightcurve (Step 5).
np_unit_indices = {'N': 8, 'P': 9}
np_total_src_count = {}
for unit_label, unit_idx in np_unit_indices.items():
    hist_np, _ = np.histogram(sensor_data[unit_idx],
                              bins=np.arange(0, real_total_duration+min_trigger_time_bin, min_trigger_time_bin),
                              density=False)
    x_np = np.arange(0, real_total_duration, min_trigger_time_bin)
    if np.mean(hist_np) > 3:
        bkg_np = fit_bkg(x_np, hist_np, x_np)
    else:
        bkg_np = np.ones(len(hist_np)) * np.mean(hist_np)
    # NOTE: input_x and output_x are identical here (x_np both times), and fit_bkg uses
    # an OLS LinearRegression with an intercept internally. For OLS with an intercept,
    # the residuals (y - prediction) sum to exactly zero *on the training points*
    # (a property of the normal equations), so np.sum(hist_np - bkg_np) would always be
    # ~0 regardless of the data. Clipping negative residuals to 0 before summing breaks
    # this degeneracy and only counts "excess above background" as source counts.
    np_total_src_count[unit_label] = np.sum(np.clip(hist_np - bkg_np, a_min=0, a_max=None))

selected_unit_label = max(np_total_src_count, key=np_total_src_count.get)
selected_unit_idx   = np_unit_indices[selected_unit_label]
print(f'[Debug] N total src count={np_total_src_count["N"]:.2f}, '
      f'P total src count={np_total_src_count["P"]:.2f}')
print(f'Selected unit for cumulative lightcurve: {selected_unit_label}')

# Determine which shift (0 or 1) actually produced the trigger(s) for
# (min_trigger_time_bin, selected_unit_idx). Step 4/5/6 all build their histograms on
# that same shifted grid, so the reused Step-3 background/mask stays consistent with
# the grid that actually triggered (rather than always assuming shift=0).
match_rows = trigger_info[
    (trigger_info[:, 1] == min_trigger_time_bin) & (trigger_info[:, 2] == selected_unit_idx)
]
if len(match_rows) > 0:
    shifts_present = sorted(set(match_rows[:, 3].astype(int)))
    chosen_shift = 0 if 0 in shifts_present else shifts_present[0]
    print(f'[Debug] (bin_size={min_trigger_time_bin}, unit={selected_unit_label}) triggered at '
          f'shift(s)={shifts_present}; using shift={chosen_shift} for the Step 4/5/6 grid.')
else:
    chosen_shift = 0
    print(f'[Debug] WARNING: unit={selected_unit_label} has no recorded trigger at '
          f'bin_size={min_trigger_time_bin} on either shift; defaulting to shift=0 grid.')
chosen_shifter = chosen_shift * 0.5 * min_trigger_time_bin

sel_mask = converged_mask_store[(chosen_shift, min_trigger_time_bin, selected_unit_idx)]
print(f'[Debug] Converged Step-3 mask for (shift={chosen_shift}, bin_size={min_trigger_time_bin}, '
      f'unit={selected_unit_label}): {int(np.sum(~sel_mask))} bins excluded out of {len(sel_mask)} total bins.')

if min_trigger_time_bin >= 0.1:
    plot_bin_list = [min_trigger_time_bin]
else:
    plot_bin_list = [min_trigger_time_bin, 0.1]

for bin_size in plot_bin_list:
    # Use chosen_shift's grid for the panel that matches min_trigger_time_bin (so it lines
    # up with the cumulative lightcurve); any other bin_size in plot_bin_list (e.g. the
    # extra 0.1s overview) falls back to shift=0, since it has no established "triggering shift".
    shift_for_this_panel   = chosen_shift if bin_size == min_trigger_time_bin else 0
    shifter_for_this_panel = shift_for_this_panel * 0.5 * bin_size
    bin_edges_full          = np.arange(shifter_for_this_panel, real_total_duration + bin_size, bin_size)
    
    # Define time range
    trigger_time_list  = [trigger_info[i][0] for i in np.argwhere(trigger_info[:, 1] == bin_size).flatten()]
    first_trigger_time = np.min(trigger_time_list)
    last_trigger_time  = np.max(trigger_time_list) + bin_size
    window_front       = first_trigger_time - trigger_backward_time
    window_back         = last_trigger_time + trigger_forward_time
    window_duration    = window_back - window_front
    sensor_data_for_plot = [
        sensor_data[i][
            np.logical_and(sensor_data[i] >= window_front, 
                           sensor_data[i] <= window_back)
            ] for i in range(10)
        ]
    
    # Derive uniform plot y range-------------------------------
    #count_rate_range_list = []
    #for plot_idx, plot_order in enumerate(plot_order_list):
    #    hist, bin_edges = np.histogram(
    #        sensor_data_for_plot[plot_order], 
    #        bins=np.linspace(window_front, 
    #                         window_back, 
    #                         int(window_duration/bin_size)+1, 
    #                         endpoint=True), 
    #        density=False)
    #    count_rate_range_list.append([np.min(hist/bin_size), np.max(hist/bin_size)])
    #plot_min_single_sensor = np.min([count_rate_range_list[i][0] for i in [0, 1, 2, 3, 5, 6, 7, 8]])
    #plot_max_single_sensor = np.max([count_rate_range_list[i][1] for i in [0, 1, 2, 3, 5, 6, 7, 8]])
    #plot_min_sensor_set    = np.min([count_rate_range_list[i][0] for i in [4, 9]])
    #plot_max_sensor_set    = np.max([count_rate_range_list[i][1] for i in [4, 9]])

    # Derive common y-axis range from the SAME bins that are actually plotted (debug)
    plot_hist_list = []

    for plot_order in plot_order_list:
        hist_plot, _ = np.histogram(
            sensor_data_for_plot[plot_order],
            bins=bin_edges_full,
            density=False
        )
        plot_hist_list.append(hist_plot / bin_size)

    # 8 individual detectors
    single_indices = [0, 1, 2, 3, 5, 6, 7, 8]

    plot_max_single_sensor = max(
        np.max(plot_hist_list[i])
        for i in single_indices
    )

    # N / P combined detectors
    set_indices = [4, 9]

    plot_max_sensor_set = max(
        np.max(plot_hist_list[i])
        for i in set_indices
    )
    #------------------------------
    
    # Plot figure
    fig1, ax1 = plt.subplots(2, 5, figsize=(10, 5))
    for plot_idx, plot_order in enumerate(plot_order_list):
        
        # Select axis
        ax = plot_axs[plot_idx]
        
        # Fill real GRB region
        ax1[ax[0], ax[1]].axvspan(real_grb_info['GRB Start'][0] - first_trigger_time, 
                                  real_grb_info['GRB End'][0] - first_trigger_time, 
                                  facecolor='gray', alpha=0.1, zorder=0)
        
        # Plot lightcurve (binned on bin_edges_full, aligned to shift_for_this_panel's grid,
        # so it stays consistent with the background/threshold line and, when this panel is
        # min_trigger_time_bin, with the cumulative lightcurve's chosen_shift grid too)
        # t=0 -> The first trigger time under the specific bin size; gray area -> ground truth GRB region; dashed line -> background; dotted line -> threshold
        hist, bin_edges = np.histogram(
            sensor_data_for_plot[plot_order], 
            bins=bin_edges_full,
            density=False)
        hist = np.append(hist, hist[-1]) # match bin_edges size
        ax1[ax[0], ax[1]].step(bin_edges - first_trigger_time, hist/bin_size, where='post', 
                               color=plot_color_list[plot_idx], linewidth=1, zorder=1) # hist/bin_size = #/s per time bin
        
        # Background and threshold: reuse the converged (iterative) Step-3 result for this
        # sensor at (shift_for_this_panel, bin_size), instead of an independent single-pass fit.
        background = converged_bkg_store[(shift_for_this_panel, bin_size, plot_order)]
        threshold = poisson.ppf(1 - 0.001/(real_total_duration/bin_size), background)
        ax1[ax[0], ax[1]].plot(bin_edges_full[:-1] - first_trigger_time, background/bin_size,
                               linestyle='--', color='black', linewidth=1, zorder=2)
        ax1[ax[0], ax[1]].plot(bin_edges_full[:-1] - first_trigger_time, threshold/bin_size,
                               linestyle=':', color='black', linewidth=1, zorder=2)

        
        # Adjust plot range -----------------------------------
        ax1[ax[0], ax[1]].set_xlim([window_front - first_trigger_time, window_back - first_trigger_time])
        #if plot_idx != 4 and plot_idx != 9:
        #    ax1[ax[0], ax[1]].set_ylim([(10 * int(plot_min_single_sensor/10)), (10 * int(plot_max_single_sensor/10) + 10)])
        #else:
        #    ax1[ax[0], ax[1]].set_ylim([(10 * int(plot_min_sensor_set/10)), (10 * int(plot_max_sensor_set/10) + 10)])
        
        # Adjust y-axis range with some margin for debugging
        #if plot_idx != 4 and plot_idx != 9:
        #
        #    # Use the common range for all single detectors
        #    y_data_min = plot_min_single_sensor
        #    y_data_max = plot_max_single_sensor+30
#
        #else:
        #
        #    # Use the common range for the combined sensor sets (N / P)
        #    y_data_min = plot_min_sensor_set
        #    y_data_max = plot_max_sensor_set+30
#
#
        ## Always include zero
        #y_min = min(0, y_data_min)
        #y_max = max(0, y_data_max)
#
        ## Add margin
        #y_range = y_max - y_min
#
        #if y_range == 0:
        #    margin = 1
        #else:
        #    margin = 0.1 * y_range   # 10% padding
#
        #ax1[ax[0], ax[1]].set_ylim(
        #    y_min - margin,
        #    y_max + margin
        #)

        # Adjust y-axis range
        # Keep a common y-axis for the 8 individual detectors
        # and another common y-axis for the N/P combined detectors.

        if plot_idx != 4 and plot_idx != 9:
            y_max = plot_max_single_sensor
        else:
            y_max = plot_max_sensor_set

        # Always start from zero
        y_min = 0

        # Add 15% headroom above the highest data point
        if y_max == 0:
            y_max = 1

        margin = 0.15 * y_max

        ax1[ax[0], ax[1]].set_ylim(
            y_min,
            y_max + margin
        )
        #------------------------------

        # Adjust tick label
        ax1[ax[0], ax[1]].tick_params(axis='both', which='major', labelsize=10)
        if ax[0] == 0 and (ax[1] == 0 or ax[1] == 1 or ax[1] == 2 or ax[1] == 3 or ax[1] == 4):
            ax1[ax[0], ax[1]].set_xticklabels([])
        
        # Add detector name
        ax1[ax[0], ax[1]].text(0.2, 0.9, 
                               f'{sensor_list[plot_order]}', color='black', fontweight='bold', fontsize=10,
                               horizontalalignment='center', verticalalignment='center',
                               transform=ax1[ax[0], ax[1]].transAxes, zorder=3)
    
    # Save figure
    fig1.supxlabel('Time [s]', fontsize=10)
    fig1.supylabel('Count Rate [#/s]', fontsize=10)
    fig1.tight_layout()
    fig1.savefig(f'./2.trigger/lightcurve_{test_fluence}_bin_{bin_size}s_shift{shift_for_this_panel}_{grb_theta}_{grb_phi}_{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}_{suffix_for_output}.png', dpi=400)
    plt.close(fig1)
    
#%%

# Redefine time range for hole range
first_trigger_time   = np.min(trigger_info[:, 0])
last_trigger_time    = np.max(trigger_info[:, 0]) + trigger_info[np.argmax(trigger_info[:, 0]), 1]
window_front    = first_trigger_time - trigger_backward_time
window_back     = last_trigger_time + trigger_forward_time

# (selected_unit_idx / selected_unit_label / chosen_shift / chosen_shifter were already
# determined earlier, right before the Step 4 plotting loop, so Step 4/5/6 all agree.)

# Extract useful data from the sensor that carrying the most significance data
# (histogram built on the chosen_shift grid, matching whichever shift actually triggered)
hist, bin_edges = np.histogram(sensor_data[selected_unit_idx], 
                               bins=np.arange(chosen_shifter, real_total_duration+min_trigger_time_bin, min_trigger_time_bin), 
                               density=False)
# # See possible uncertainty of real data (only pre and post window to fit bkg)
# hist_pre_post = np.concatenate((hist[int(window_front/min_trigger_time_bin): int(first_trigger_time/min_trigger_time_bin)], 
#                                 hist[int(last_trigger_time/min_trigger_time_bin)+1: int(window_back/min_trigger_time_bin)+1]))
# time_pre_post = np.concatenate((np.arange(window_front, first_trigger_time, min_trigger_time_bin), 
#                                 np.arange(last_trigger_time+min_trigger_time_bin, 
#                                           window_back+min_trigger_time_bin, 
#                                           min_trigger_time_bin)))

# 計算正確的索引範圍 (generalized for a possibly-shifted grid via chosen_shifter)
start_idx = max(0, int(np.floor((window_front - chosen_shifter)/min_trigger_time_bin)))
end_idx = min(len(hist), int(np.ceil((window_back - chosen_shifter)/min_trigger_time_bin)) + 1)

# 確保有有效數據
if end_idx <= start_idx:
    print(f"Error: Invalid range! start_idx={start_idx}, end_idx={end_idx}")
    raise ValueError("Invalid time window range")

hist_for_plot = hist[start_idx:end_idx]
# 使用索引生成時間陣列 (offset by chosen_shifter so it lines up with the chosen grid)
time_for_plot = chosen_shifter + (start_idx + np.arange(len(hist_for_plot))) * min_trigger_time_bin

# 除錯輸出
print(f"len(time_for_plot): {len(time_for_plot)}, range: [{time_for_plot[0]:.3f}, {time_for_plot[-1]:.3f}]")

# 除錯輸出
print(f"window_front: {window_front}, window_back: {window_back}")
print(f"min_trigger_time_bin: {min_trigger_time_bin}, chosen_shift: {chosen_shift}")
print(f"start_idx: {start_idx}, end_idx: {end_idx}")
print(f"len(hist_for_plot): {len(hist_for_plot)}, len(time_for_plot): {len(time_for_plot)}")
#hist_for_plot = hist[int(window_front/min_trigger_time_bin): int(window_back/min_trigger_time_bin)+1]
#time_for_plot = np.arange(window_front, window_back+min_trigger_time_bin, min_trigger_time_bin)[:len(hist_for_plot)] # np.arange bug

# Use the background model that converged during the iterative Step 3 fitting, on the
# chosen_shift grid, for the selected unit, sliced to the plotting window.
# # See possible uncertainty of real data (only pre and post window to fit bkg)
# bkg             = fit_bkg(time_pre_post, hist_pre_post, time_for_plot)
print(f"Using converged background from Step 3 for unit={selected_unit_label}, "
      f"shift={chosen_shift}, bin_size={min_trigger_time_bin}")

# ============================================================
# Debug: which background MODEL is behind the cumulative light curve?
# This is the single combination (chosen_shift, min_trigger_time_bin, selected_unit)
# whose Step-3 converged background is subtracted to build the cumulative curve,
# and therefore drives zero_point / total_flux / T05 / T25 / T75 / T95 / T50 / T90.
# ============================================================
sel_is_constant = constant_bkg_store[(chosen_shift, min_trigger_time_bin, selected_unit_idx)]
sel_fit_mean    = fit_mean_store[(chosen_shift, min_trigger_time_bin, selected_unit_idx)]
sel_n_excluded  = int(np.sum(~converged_mask_store[(chosen_shift, min_trigger_time_bin, selected_unit_idx)]))
sel_n_bins      = len(converged_mask_store[(chosen_shift, min_trigger_time_bin, selected_unit_idx)])

print("\n>>>>>>>>>> CUMULATIVE LIGHT CURVE BACKGROUND MODEL <<<<<<<<<<")
print(f"  unit                = {selected_unit_label} (idx={selected_unit_idx})")
print(f"  min_trigger_time_bin= {min_trigger_time_bin} s")
print(f"  shift               = {chosen_shift}")
print(f"  BACKGROUND MODEL    = "
      f"{'CONSTANT (flat line, mean of the fitted bins)' if sel_is_constant else '2nd-ORDER POLYNOMIAL'}")
print(f"  mean counts/bin of the final fitting sample = {sel_fit_mean:.4f} "
      f"(constant is used when this is <= 3)")
print(f"  bins excluded by the iterative fit = {sel_n_excluded} / {sel_n_bins}")
print(">>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>\n")
# ============================================================
# Debug: compare OLD-style background with NEW converged background
# ============================================================

# Reconstruct the full time grid explicitly
x_full = np.arange(
    chosen_shifter,
    real_total_duration,
    min_trigger_time_bin
)

# OLD algorithm: fit background using all bins
old_bkg = fit_bkg(
    x_full,
    hist,
    x_full
)

# NEW algorithm: converged background from Step 3
new_bkg_full = converged_bkg_store[
    (chosen_shift, min_trigger_time_bin, selected_unit_idx)
]

print("\n========== Background Comparison ==========")
print(f"selected_unit_idx    = {selected_unit_idx}")
print(f"selected_unit_label  = {selected_unit_label}")
print(f"chosen_shift         = {chosen_shift}")
print(f"min_trigger_time_bin = {min_trigger_time_bin}")

print(f"len(hist)          = {len(hist)}")
print(f"len(x_full)        = {len(x_full)}")
print(f"len(old_bkg)       = {len(old_bkg)}")
print(f"len(new_bkg_full)  = {len(new_bkg_full)}")

print("max |old-new| =",
      np.max(np.abs(old_bkg - new_bkg_full)))

print("mean |old-new| =",
      np.mean(np.abs(old_bkg - new_bkg_full)))

print("allclose =",
      np.allclose(old_bkg, new_bkg_full))

print("============================================\n")

# ============================================================
# Debug: compare OLD vs NEW cumulative light curve
# ============================================================

old_bkg_plot = old_bkg[start_idx:end_idx]
new_bkg_plot = new_bkg_full[start_idx:end_idx]

old_hist_src = hist_for_plot - old_bkg_plot
new_hist_src = hist_for_plot - new_bkg_plot

old_cumsum = np.cumsum(old_hist_src)
new_cumsum = np.cumsum(new_hist_src)

print("\n========== Cumulative Comparison ==========")

print("max |old cumsum - new cumsum| =",
      np.max(np.abs(old_cumsum - new_cumsum)))

print("mean |old cumsum - new cumsum| =",
      np.mean(np.abs(old_cumsum - new_cumsum)))

print("final old cumsum =", old_cumsum[-1])
print("final new cumsum =", new_cumsum[-1])

print("============================================\n")

# Use converged background from Step 3
bkg = new_bkg_full[start_idx:end_idx]

hist_src        = hist_for_plot - bkg
hist_src_cumsum = np.cumsum(hist_src)

#bkg = converged_bkg_store[(chosen_shift, min_trigger_time_bin, selected_unit_idx)][start_idx:end_idx]
#hist_src        = hist_for_plot - bkg
#hist_src_cumsum = np.cumsum(hist_src)
zero_point      = np.mean(hist_src_cumsum[:int(trigger_backward_time/min_trigger_time_bin)])
hist_src_cumsum = hist_src_cumsum - zero_point
total_flux      = np.mean(hist_src_cumsum[int(len(hist_src_cumsum) - (trigger_forward_time - trigger_forward_gap)/min_trigger_time_bin):])

# Plot accumulative light curve
# t=0 -> The first trigger time among all triggers; gray area -> ground truth GRB region; dashed line -> background; dotted line -> threshold
fig = plt.figure()
plt.step(time_for_plot - first_trigger_time, hist_src_cumsum, where='post', zorder=1)

# Calculate GRB duration
T25 = (np.where(np.diff(np.sign(hist_src_cumsum - total_flux * 0.25)))[0][-1]+1) * min_trigger_time_bin + window_front
T75 = (np.where(np.diff(np.sign(hist_src_cumsum - total_flux * 0.75)))[0][0] +1) * min_trigger_time_bin + window_front
T50 = T75 - T25
T05 = (np.where(np.diff(np.sign(hist_src_cumsum - total_flux * 0.05)))[0][-1]+1) * min_trigger_time_bin + window_front
T95 = (np.where(np.diff(np.sign(hist_src_cumsum - total_flux * 0.95)))[0][0] +1) * min_trigger_time_bin + window_front
T90 = T95 - T05

# Label GRB duration on accumulative light curve
T05_to_trigger = T05 - first_trigger_time
T25_to_trigger = T25 - first_trigger_time
T75_to_trigger = T75 - first_trigger_time
T95_to_trigger = T95 - first_trigger_time
plt.hlines(y=zero_point, xmin=window_front-first_trigger_time, xmax=window_back-first_trigger_time, color='gray', linestyles=':', zorder=2)
plt.hlines(y=total_flux * 0.05, xmin=window_front-first_trigger_time, xmax=window_back-first_trigger_time, color='gray', linestyles=':', zorder=2)
plt.hlines(y=total_flux * 0.25, xmin=window_front-first_trigger_time, xmax=window_back-first_trigger_time, color='gray', linestyles=':', zorder=2)
plt.hlines(y=total_flux * 0.75, xmin=window_front-first_trigger_time, xmax=window_back-first_trigger_time, color='gray', linestyles=':', zorder=2)
plt.hlines(y=total_flux * 0.95, xmin=window_front-first_trigger_time, xmax=window_back-first_trigger_time, color='gray', linestyles=':', zorder=2)
plt.hlines(y=total_flux, xmin=window_front-first_trigger_time, xmax=window_back-first_trigger_time, color='gray', linestyles=':', zorder=2)
plt.vlines(x=T05_to_trigger, ymin=0, ymax=np.max(hist_src_cumsum), color='r', linestyles='--', zorder=4)
plt.vlines(x=T25_to_trigger, ymin=0, ymax=np.max(hist_src_cumsum), color='b', linestyles='--', zorder=3)
plt.vlines(x=T75_to_trigger, ymin=0, ymax=np.max(hist_src_cumsum), color='b', linestyles='--', zorder=3)
plt.vlines(x=T95_to_trigger, ymin=0, ymax=np.max(hist_src_cumsum), color='r', linestyles='--', zorder=4)

# Check real GRB
plt.axvspan(real_grb_info['GRB Start'][0] - first_trigger_time, 
            real_grb_info['GRB End'][0] - first_trigger_time, 
            facecolor='gray', alpha=0.1, zorder=0)

plt.xlabel('Time [s]')
plt.ylabel('Accumulative Count [#]')
fig.tight_layout()
fig.savefig(f'./2.trigger/accumulative_{test_fluence}_minBin_{min_trigger_time_bin}s_shift{chosen_shift}_unit_{sensor_list[selected_unit_idx]}_{grb_theta}_{grb_phi}_{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}_{suffix_for_output}.png', dpi=400)

#%%

# Extract bkg and src to as output
# bkg_for_each_sensor[sensor_idx] shape: (n_energy_bands, n_time_bins)
# src_for_each_sensor[sensor_idx] shape: (n_energy_bands, n_time_bins)
#
# Each (sensor, energy band) pair gets its OWN iterative background fit, run exactly the
# same way as Step 3 (iterative_bkg_fit on the full-duration chosen_shift grid): fit the
# background, drop the bins whose counts exceed the Poisson threshold, refit, and repeat
# until the excluded set stops changing. The background used for the source/background
# counts below is therefore the converged one for that specific energy band, scaled
# naturally to that band's own count rate.
bkg_for_each_sensor = []
src_for_each_sensor = []
ebin_constant_bkg_store = {}  # key: (sensor_idx, ebin_idx) -> True if flat (mean) background was used
ebin_fit_mean_store     = {}  # key: (sensor_idx, ebin_idx) -> mean counts/bin of the final fitting sample

x_full_for_ebin = np.arange(chosen_shifter, real_total_duration, min_trigger_time_bin)
for sensor_idx in range(8):
    bkg_per_ebin = []
    src_per_ebin = []
    for ebin_idx in range(n_energy_bands):
        e_lo, e_hi = energy_band_list[ebin_idx]
        energy_mask = (sensor_energy[sensor_idx] >= e_lo) & (sensor_energy[sensor_idx] < e_hi)
        time_in_ebin = sensor_data[sensor_idx][energy_mask]

        hist, bin_edges = np.histogram(time_in_ebin,
                                       bins=np.arange(chosen_shifter, real_total_duration + min_trigger_time_bin, min_trigger_time_bin),
                                       density=False)
        start_idx = max(0, int(np.floor((window_front - chosen_shifter) / min_trigger_time_bin)))
        end_idx   = min(len(hist), int(np.ceil((window_back - chosen_shifter) / min_trigger_time_bin)) + 1)

        hist_for_plot = hist[start_idx:end_idx]
        time_for_plot = chosen_shifter + (start_idx + np.arange(len(hist_for_plot))) * min_trigger_time_bin

        # Independent iterative background fit for this energy band, over the full duration
        # (same grid and same procedure as Step 3), then sliced to the plotting window.
        is_extra_band = ebin_idx >= n_energy_bins
        ebin_label = (f"Step6 sensor={sensor_list[sensor_idx]}(idx={sensor_idx}) "
                      f"ebin=({int(e_lo)}-{int(e_hi)}keV)"
                      f"{' [extra ref band]' if is_extra_band else ''} shift={chosen_shift}")
        bkg_full_for_ebin, thr_full_for_ebin, ebin_converged_mask, _, ebin_used_constant, ebin_fit_mean = iterative_bkg_fit(
            x_full_for_ebin, hist, real_total_duration, min_trigger_time_bin,
            label=ebin_label, verbose=False)
        ebin_constant_bkg_store[(sensor_idx, ebin_idx)] = ebin_used_constant
        ebin_fit_mean_store[(sensor_idx, ebin_idx)]     = ebin_fit_mean

        print(f'[Debug] Step 6 sensor={sensor_list[sensor_idx]}(idx={sensor_idx}), '
              f'ebin=({int(e_lo)}-{int(e_hi)}keV)'
              f'{" [extra ref band]" if is_extra_band else ""}, shift={chosen_shift}: '
              f'own iterative fit excluded {int(np.sum(~ebin_converged_mask))} bins out of '
              f'{len(ebin_converged_mask)} total bins, '
              f'bkg model={"CONSTANT" if ebin_used_constant else "2nd-order poly"} '
              f'(mean counts/bin={ebin_fit_mean:.4f}).')

        bkg      = bkg_full_for_ebin[start_idx:end_idx]
        hist_src = hist_for_plot - bkg
        bkg_per_ebin.append(bkg)
        src_per_ebin.append(hist_src)

    bkg_for_each_sensor.append(bkg_per_ebin)   # shape: [8][n_energy_bands][n_time_bins]
    src_for_each_sensor.append(src_per_ebin)

# ============================================================
# Debug: Step 6 background model summary (per sensor / energy band)
# Which (sensor, energy band) fits fell back to a FLAT (mean) background because
# np.mean(y_fit) <= 3, instead of the 2nd-order polynomial fit? Splitting into energy
# bands lowers the counts per bin, so this is expected to happen more often here
# than in Step 3.
# ============================================================
print("\n========== Step 6 Background Model Summary (per sensor / energy band) ==========")
print("constant = np.mean(counts/bin) <= 3 -> flat background; otherwise 2nd-order polynomial")
n_const_ebin = sum(1 for v in ebin_constant_bkg_store.values() if v)
n_ebin_total = len(ebin_constant_bkg_store)
print(f"Constant background used in {n_const_ebin} / {n_ebin_total} (sensor, energy band) fits.")
for ebin_idx in range(n_energy_bands):
    e_lo = int(energy_band_list[ebin_idx][0])
    e_hi = int(energy_band_list[ebin_idx][1])
    band_tag = " [extra ref band]" if ebin_idx >= n_energy_bins else ""
    const_sensors = [sensor_list[s] for s in range(8) if ebin_constant_bkg_store[(s, ebin_idx)]]
    means_this_band = [ebin_fit_mean_store[(s, ebin_idx)] for s in range(8)]
    mean_lo, mean_hi = np.min(means_this_band), np.max(means_this_band)
    if len(const_sensors) == 0:
        tag = "polynomial for all 8 sensors"
    elif len(const_sensors) == 8:
        tag = "CONSTANT for all 8 sensors"
    else:
        tag = f"CONSTANT for {len(const_sensors)}/8 -> {', '.join(const_sensors)}"
    print(f"  ({e_lo}-{e_hi}keV){band_tag}: {tag}  "
          f"(mean counts/bin range: {mean_lo:.4f} - {mean_hi:.4f})")
print("================================================================================\n")

# Sum over bkg and src counts in T90
# sensor_src_count_list[sensor_idx][ebin_idx] = scalar count
sensor_bkg_count_list = []
sensor_src_count_list = []
for sensor_idx in range(8):
    bkg_counts_per_ebin = []
    src_counts_per_ebin = []
    for ebin_idx in range(n_energy_bands):
        t_start_idx = int((trigger_backward_time + T05_to_trigger) / min_trigger_time_bin)
        t_end_idx   = int((trigger_backward_time + T95_to_trigger) / min_trigger_time_bin) + 1
        bkg_val = np.sum(bkg_for_each_sensor[sensor_idx][ebin_idx][t_start_idx:t_end_idx])
        src_val = np.sum(src_for_each_sensor[sensor_idx][ebin_idx][t_start_idx:t_end_idx])
        bkg_counts_per_ebin.append(max(bkg_val, 0))  # Ensure non-negative count
        src_counts_per_ebin.append(max(src_val, 0))  # Ensure non-negative count
    sensor_bkg_count_list.append(bkg_counts_per_ebin)
    sensor_src_count_list.append(src_counts_per_ebin)

# Mimic to deal with attitude data
satellite_attitude = pd.read_csv(f'./1.input/satellite_attitude_{test_fluence}_{grb_theta}_{grb_phi}_{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}.csv')
trigger_mid_time       = (T25 + T75)/2
trigger_mid_time_idx = (np.abs(satellite_attitude['Time'] - trigger_mid_time)).argmin()
Qw   = satellite_attitude['Qw'][trigger_mid_time_idx]
Qx   = satellite_attitude['Qx'][trigger_mid_time_idx]
Qy   = satellite_attitude['Qy'][trigger_mid_time_idx]
Qz   = satellite_attitude['Qz'][trigger_mid_time_idx]
ECIx = satellite_attitude['ECIx'][trigger_mid_time_idx]
ECIy = satellite_attitude['ECIy'][trigger_mid_time_idx]
ECIz = satellite_attitude['ECIz'][trigger_mid_time_idx]

# Save trigger output
# Column order: regular SRC bins -> regular BKG bins -> extra reference SRC bands ->
# extra reference BKG bands, so the original column layout is untouched and the extra
# bands sit at the end of the src/bkg block.
src_bkg_dict = {}
sensor_names = ['NN', 'NP', 'NT', 'NB', 'PN', 'PP', 'PT', 'PB']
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
for sensor_idx, name in enumerate(sensor_names):
    for ebin_idx in range(n_energy_bins, n_energy_bands):
        e_lo = int(energy_band_list[ebin_idx][0])
        e_hi = int(energy_band_list[ebin_idx][1])
        src_bkg_dict[f'{name} SRC Count ({e_lo}-{e_hi}keV)'] = [sensor_src_count_list[sensor_idx][ebin_idx]]
for sensor_idx, name in enumerate(sensor_names):
    for ebin_idx in range(n_energy_bins, n_energy_bands):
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
trigger_output.to_csv(f'./2.trigger/trigger_output_{test_fluence}_{grb_theta}_{grb_phi}_{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}_shift{chosen_shift}_{suffix_for_output}.csv', index=False)
#====================
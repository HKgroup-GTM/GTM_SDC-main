#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GTM_Trigger_Find_Standalone.py

GTM Trigger Algorithm - Standalone Version

Algorithm flow
--------------
1. Construct light curves for:
   - 13 time bin sizes
   - 2 half-bin shift states
   - 8 detectors + Master unit + Slave unit
   => 13 * 2 * 10 = 260 LC cases

2. For each LC case:
   - Calculate the initial background model and threshold.
   - N_avg is defined as the average count/bin of the lowest 1%
     of bins within the user-defined search interval.
   - If N_avg > 3:
       background = linear regression
     else:
       background = constant level
   - Remove all bins whose counts exceed the threshold.

3. Iteratively repeat step 2 until no bin exceeds the threshold.
   The resulting background model and threshold are then fixed
   for this LC case.

4. Using the final background model and threshold:
   - Determine trigger bins.
   - Record the earliest trigger time.
   - Record the latest trigger time.
   - Find the minimum time bin size with a detected trigger.

5. Select the unit (Master or Slave) with the larger total source
   counts, and use the minimum trigger bin size and its corresponding
   final background model to construct the cumulative light curve.

   Time window:
       min_trigger_time - 30 s
       to
       max_trigger_time + 30 s

   Zero-point correction:
       cumulative count - average cumulative count in the first 30 s

   100% cumulative flux:
       average cumulative count during the final 20 s

   Then calculate T50 and T90.

6. Using the minimum trigger bin size detector LCs:
   report source and background counts within T90
   separately for six energy bins:
       50-100 keV
       100-150 keV
       150-200 keV
       200-250 keV
       250-350 keV
       350-500 keV
"""

### package ###
import os
import numpy as np
import pandas as pd
from datetime import datetime
from itertools import product

import matplotlib.pyplot as plt
plt.style.use('default')

from scipy.stats import poisson

from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import LinearRegression
#====================


### variable ###

# ============================================================
# Input / simulation parameters
# ============================================================

# Select whether the input is self-defined or from effective area table
is_self_defined_simulated_GRB = True

# Select a spectrum type
# table_number = 1 # medium
# table_number = 2 # hard
table_number = 3    # soft

if table_number == 1:
    spectrum_type = 'medium'
elif table_number == 2:
    spectrum_type = 'hard'
elif table_number == 3:
    spectrum_type = 'soft'

if is_self_defined_simulated_GRB:
    table_number = None
    spectrum_type = 'self-defined'


# GRB properties
test_fluence = 4e-5
grb_theta = 135
grb_phi = 300

# GT attributes
GT_alpha = '-0p5'
GT_E_peak = 100

# Output suffix
suffix_for_output = '6bins_new_algorithm'


# ============================================================
# Input files
# ============================================================

input_csv_path = (
    f'./1.input/'
    f'lightcurve_{test_fluence}_{grb_theta}_{grb_phi}_'
    f'{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}.csv'
)

real_grb_info_csv_path = (
    f'./1.input/'
    f'real_grb_info_{test_fluence}_{grb_theta}_{grb_phi}_'
    f'{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}.csv'
)


# ============================================================
# Detector mapping
# ============================================================

detector_to_gtm = {
    1: (1, 'S1'),
    2: (1, 'S4'),
    3: (1, 'S2'),
    4: (1, 'S3'),
    5: (0, 'M4'),
    6: (0, 'M1'),
    7: (0, 'M2'),
    8: (0, 'M3'),
}


# ============================================================
# Output
# ============================================================

output_dir = './2.trigger'

file_name = (
    f'{test_fluence}_{grb_theta}_{grb_phi}_{spectrum_type}_'
    f'alpha{GT_alpha}_Ep{GT_E_peak}_{suffix_for_output}'
)


# ============================================================
# Trigger search parameters
# ============================================================

# User-defined curve search interval
#
# This interval is used to calculate N_avg:
# average count/bin of the lowest 1% bins.
#
# Set these according to the original GUI search interval.
search_t0 = 0.0
search_t1 = 60.0


# Time bin sizes
bin_size_list = [
    0.001,
    0.002,
    0.005,
    0.01,
    0.02,
    0.05,
    0.1,
    0.2,
    0.5,
    1.0,
    2.0,
    5.0,
    10.0,
]


# False alarm probability
#
# Overall false alarm probability < 0.1%
#
# p_single = 0.001 / (T_obs / bin_size)
#
threshold_p_value = 0.001


# Half-bin shift
shift_flag_list = [0, 1]


# Number of seconds used before/after trigger interval
cumulative_margin = 30.0


# Final 20 s used to estimate 100% cumulative flux
flux_tail_duration = 20.0


# Best unit is selected according to total source counts
# from Master / Slave.
best_unit_candidates = ['Master', 'Slave']


# Six energy bins used for output
energy_bins = [
    (50, 100),
    (100, 150),
    (150, 200),
    (200, 250),
    (250, 350),
    (350, 500),
]

#====================


### function ###

def csv2df(csv):
    """Read input CSV."""
    df = pd.read_csv(csv, sep=',')
    return df


def recover_time(day_of_year, hour, minute, second):
    """Convert DOY/hour/minute/second into UTC string."""

    year = datetime.now().year

    day_of_year = str(day_of_year).rjust(3, '0')
    hour = str(hour).rjust(2, '0')
    minute = str(minute).rjust(2, '0')
    second = str(second).rjust(2, '0')

    time = (
        datetime.strptime(
            f'{year}-{day_of_year} {hour}:{minute}:{second}',
            '%Y-%j %H:%M:%S'
        )
        .strftime('%Y-%m-%d %H:%M:%S')
    )

    return time


def convert_lightcurve_to_gtm_format(
    lightcurve_df,
    detector_to_gtm,
    ref_utc=None
):
    """
    Convert:
        Time / Detector / Energy

    into:
        GTM ID / Sensor Name / Relative Time / ADC

    The original Energy column is preserved for energy-resolved
    count calculation in the final reporting stage.
    """

    df = lightcurve_df.copy()

    df['GTM ID'] = df['Detector'].map(
        lambda d: detector_to_gtm[d][0]
    )

    df['Sensor Name'] = df['Detector'].map(
        lambda d: detector_to_gtm[d][1]
    )

    df['Relative Time'] = df['Time']

    # Keep the original interpretation used by the previous code.
    df['ADC'] = df['Energy']

    if ref_utc is not None:

        abs_time = ref_utc + pd.to_timedelta(
            df['Time'],
            unit='s'
        )

        df['Day of Year'] = abs_time.dt.dayofyear
        df['Hour'] = abs_time.dt.hour
        df['Minute'] = abs_time.dt.minute
        df['Second'] = abs_time.dt.second

    else:

        print(
            'Warning: 沒有提供 ref_utc，'
            'Day of Year/Hour/Minute/Second 先填 0。'
        )

        df['Day of Year'] = 0
        df['Hour'] = 0
        df['Minute'] = 0
        df['Second'] = 0

    return df


# ============================================================
# Detector / Unit grouping
# ============================================================

def build_lc_groups(df):
    """
    Construct the 10 LC groups:

        M1, M2, M3, M4
        S1, S2, S3, S4
        Master
        Slave
    """

    groups = {}

    for detector, (_, sensor_name) in detector_to_gtm.items():

        groups[sensor_name] = df[
            df['Detector'] == detector
        ].copy()

    groups['Master'] = df[
        df['GTM ID'] == 0
    ].copy()

    groups['Slave'] = df[
        df['GTM ID'] == 1
    ].copy()

    return groups


# ============================================================
# N_avg
# ============================================================

def calculate_n_avg(
    hist,
    bin_edges,
    search_t0,
    search_t1
):
    """
    Calculate N_avg according to the new definition:

        N_avg =
        average count/bin of the lowest 1% bins

    within the user-defined search interval.
    """

    bin_centers = (
        bin_edges[:-1] + bin_edges[1:]
    ) / 2.0

    search_mask = (
        (bin_centers >= search_t0) &
        (bin_centers <= search_t1)
    )

    search_hist = hist[search_mask]

    if len(search_hist) == 0:
        raise ValueError(
            'The user-defined search interval contains no bins.'
        )

    # At least one bin must be selected.
    n_lowest = max(
        1,
        int(np.ceil(len(search_hist) * 0.01))
    )

    lowest_counts = np.sort(search_hist)[:n_lowest]

    n_avg = np.mean(lowest_counts)

    return n_avg


# ============================================================
# Background fitting
# ============================================================

def fit_bkg(x, y, text_x):
    """
    Linear regression background model.

    This corresponds to:
        N_avg > 3
    """

    scaler_x = StandardScaler()
    scaler_y = StandardScaler()

    train_x = scaler_x.fit_transform(
        x[..., None]
    )

    train_y = scaler_y.fit_transform(
        y[..., None]
    )

    model = make_pipeline(
        LinearRegression()
    )

    model.fit(
        train_x,
        train_y.ravel()
    )

    prediction = scaler_y.inverse_transform(
        model.predict(
            scaler_x.transform(
                text_x[..., None]
            )
        ).reshape(-1, 1)
    )

    return prediction.flatten()


def calculate_background_and_threshold(
    hist,
    bin_edges,
    threshold_p_value,
    search_t0,
    search_t1,
    excluded_indices=None
):
    """
    Calculate background model and Poisson threshold.

    N_avg is calculated from the lowest 1% counts inside
    the user-defined search interval.

    Background:
        N_avg > 3  -> linear regression
        N_avg <= 3 -> constant N_avg
    """

    if excluded_indices is None:
        excluded_indices = np.array([], dtype=int)

    valid_mask = np.ones(
        len(hist),
        dtype=bool
    )

    if len(excluded_indices) > 0:
        valid_mask[excluded_indices] = False

    valid_hist = hist[valid_mask]
    valid_bin_edges = bin_edges[:-1][valid_mask]

    if len(valid_hist) == 0:
        raise ValueError(
            'No bins remain for background fitting.'
        )

    # --------------------------------------------------------
    # Calculate N_avg from the lowest 1% bins
    # --------------------------------------------------------

    bin_centers = (
        bin_edges[:-1] + bin_edges[1:]
    ) / 2.0

    search_mask = (
        (bin_centers >= search_t0) &
        (bin_centers <= search_t1) &
        valid_mask
    )

    search_hist = hist[search_mask]

    if len(search_hist) == 0:
        # Fallback: use all remaining bins.
        search_hist = valid_hist

    n_lowest = max(
        1,
        int(np.ceil(len(search_hist) * 0.01))
    )

    n_avg = np.mean(
        np.sort(search_hist)[:n_lowest]
    )

    # --------------------------------------------------------
    # Background model
    # --------------------------------------------------------

    if n_avg > 3:

        background = fit_bkg(
            valid_bin_edges,
            valid_hist,
            bin_edges[:-1]
        )

        background_model = 'linear'

    else:

        background = np.ones(
            len(hist)
        ) * n_avg

        background_model = 'constant'

    # --------------------------------------------------------
    # Poisson threshold
    #
    # p_single =
    # 0.001 / (T_obs / bin_size)
    #
    # Here T_obs is represented by the total time covered
    # by the histogram.
    # --------------------------------------------------------

    bin_size = bin_edges[1] - bin_edges[0]

    T_obs = len(hist) * bin_size

    number_of_trials = T_obs / bin_size

    p_single = threshold_p_value / number_of_trials

    threshold = np.nan_to_num(
        poisson.ppf(
            1 - p_single,
            background
        )
    )

    return (
        background,
        threshold,
        n_avg,
        background_model,
        p_single
    )


# ============================================================
# Construct LC
# ============================================================

def make_histogram(
    data,
    bin_size,
    shift_flag,
    data_start_time,
    data_end_time
):
    """
    Construct one LC for one detector/unit.

    shift_flag = 0:
        normal bins

    shift_flag = 1:
        half-bin shifted bins
    """

    shift = 0.5 * bin_size * shift_flag

    start = data_start_time + shift

    # Make sure the bin edges cover the available data.
    bin_edges = np.arange(
        start,
        data_end_time + bin_size,
        bin_size
    )

    if len(bin_edges) < 2:
        return np.array([]), np.array([])

    hist, bin_edges = np.histogram(
        data['Relative Time'],
        bins=bin_edges,
        density=False
    )

    return hist, bin_edges


# ============================================================
# Determine final background model
# ============================================================

def determine_final_background(
    hist,
    bin_edges,
    threshold_p_value,
    search_t0,
    search_t1,
    max_iterations=50
):
    """
    Iteratively determine the final background model.

    Algorithm
    ---------
    1. Calculate N_avg from the lowest 1% counts in the search interval.
    2. If N_avg > 3, fit a linear background.
       Otherwise, use a constant background equal to N_avg.
    3. Calculate the Poisson threshold.
    4. Find bins whose counts exceed the threshold.
    5. Remove all bins from the first trigger bin to the last trigger bin.
    6. Concatenate the remaining bins and repeat the process.
    7. Stop when no trigger bins remain.
    8. Use the final background model to calculate the background
       and threshold over the ORIGINAL light curve.

    Important
    ---------
    The removed bins are deleted from the CURRENT light curve at every
    iteration. We do NOT accumulate an exclusion mask on the original
    histogram, because that can incorrectly remove all bins.
    """

    # ------------------------------------------------------------
    # Original LC
    # ------------------------------------------------------------
    original_hist = np.asarray(hist, dtype=float).copy()
    original_x = np.asarray(bin_edges[:-1], dtype=float).copy()

    if len(original_hist) == 0:
        raise ValueError("Input histogram is empty.")

    if len(original_hist) != len(original_x):
        raise ValueError(
            f"Histogram and bin positions have different lengths: "
            f"{len(original_hist)} vs {len(original_x)}"
        )

    # Actual bin size
    if len(bin_edges) < 2:
        raise ValueError("bin_edges must contain at least two elements.")

    bin_size = bin_edges[1] - bin_edges[0]

    if bin_size <= 0:
        raise ValueError("Invalid bin size.")

    # Number of independent trials.
    #
    # T_obs / bin_size is approximately the number of time bins.
    # Since hist already contains the actual number of bins, using
    # len(original_hist) avoids the off-by-one problem from bin_edges.
    n_trials = len(original_hist)

    if n_trials <= 0:
        raise ValueError("No valid time bins available.")

    p_single = threshold_p_value / n_trials

    # ------------------------------------------------------------
    # Current LC used for iterative background determination
    # ------------------------------------------------------------
    current_hist = original_hist.copy()
    current_x = original_x.copy()

    # Keep track of the original indices that were removed.
    #
    # current_original_indices[k] tells us which original LC bin
    # corresponds to current_hist[k].
    current_original_indices = np.arange(len(original_hist))

    removed_original_indices = []

    final_n_avg = None
    final_background_model = None
    final_background_current = None
    final_threshold_current = None
    n_iteration = 0

    # ============================================================
    # Iterative background determination
    # ============================================================
    for iteration in range(max_iterations):

        n_iteration = iteration + 1

        if len(current_hist) == 0:
            raise RuntimeError(
                "All bins were removed during background determination. "
                "No bins remain to estimate the background."
            )

        # --------------------------------------------------------
        # 1. Select bins inside the user-defined search interval
        # --------------------------------------------------------
        search_mask = (
            (current_x >= search_t0) &
            (current_x <= search_t1)
        )

        search_hist = current_hist[search_mask]

        # If the search interval contains no remaining bins,
        # fall back to all remaining bins.
        if len(search_hist) == 0:
            search_hist = current_hist

        # --------------------------------------------------------
        # 2. Calculate N_avg
        #
        # N_avg = average of the lowest 1% count bins
        # --------------------------------------------------------
        n_lowest = max(
            1,
            int(np.ceil(len(search_hist) * 0.01))
        )

        sorted_search_hist = np.sort(search_hist)

        n_avg = np.mean(
            sorted_search_hist[:n_lowest]
        )

        final_n_avg = n_avg

        # --------------------------------------------------------
        # 3. Determine background model
        # --------------------------------------------------------
        if n_avg > 3:

            # Linear background
            background_current = fit_bkg(
                current_x,
                current_hist,
                current_x
            )

            background_model = "linear"

        else:

            # Constant background
            background_current = np.full(
                len(current_hist),
                n_avg,
                dtype=float
            )

            background_model = "constant"

        # --------------------------------------------------------
        # Protect against invalid background values
        # --------------------------------------------------------
        background_current = np.asarray(
            background_current,
            dtype=float
        )

        background_current = np.nan_to_num(
            background_current,
            nan=n_avg,
            posinf=n_avg,
            neginf=n_avg
        )

        # Poisson mean cannot be negative
        background_for_poisson = np.clip(
            background_current,
            0,
            None
        )

        # --------------------------------------------------------
        # 4. Calculate Poisson threshold
        # --------------------------------------------------------
        threshold_current = poisson.ppf(
            1 - p_single,
            background_for_poisson
        )

        threshold_current = np.asarray(
            threshold_current,
            dtype=float
        )

        threshold_current = np.nan_to_num(
            threshold_current,
            nan=np.inf,
            posinf=np.inf,
            neginf=0
        )

        # --------------------------------------------------------
        # 5. Find trigger bins
        # --------------------------------------------------------
        trigger_mask = (
            current_hist > threshold_current
        )

        trigger_indices = np.where(trigger_mask)[0]

        print(
            f"    iteration {n_iteration:2d}: "
            f"remaining bins = {len(current_hist):6d}, "
            f"N_avg = {n_avg:.4f}, "
            f"background = {background_model}, "
            f"trigger bins = {len(trigger_indices)}"
        )

        # --------------------------------------------------------
        # 6. If no trigger remains, background determination ends
        # --------------------------------------------------------
        if len(trigger_indices) == 0:

            final_background_model = background_model
            final_background_current = background_current
            final_threshold_current = threshold_current

            break

        # --------------------------------------------------------
        # 7. Remove ALL bins between the first and last trigger
        #
        # This is the important part:
        #
        #     first trigger
        #          |
        #          v
        #    X X X X X X X
        #          ^
        #          |
        #     last trigger
        #
        # All bins inside this region are removed together.
        # The remaining bins before and after are concatenated.
        # --------------------------------------------------------
        first_trigger = trigger_indices[0]
        last_trigger = trigger_indices[-1]

        exclude_mask = np.ones(
            len(current_hist),
            dtype=bool
        )

        exclude_mask[
            first_trigger:last_trigger + 1
        ] = False

        # Save original indices of removed bins
        removed_now = current_original_indices[
            ~exclude_mask
        ]

        removed_original_indices.extend(
            removed_now.tolist()
        )

        # --------------------------------------------------------
        # 8. Concatenate remaining bins
        #
        # IMPORTANT:
        # current_x keeps the ORIGINAL time positions.
        # We do not renumber the bins after deletion.
        # --------------------------------------------------------
        current_hist = current_hist[
            exclude_mask
        ]

        current_x = current_x[
            exclude_mask
        ]

        current_original_indices = (
            current_original_indices[
                exclude_mask
            ]
        )

        # If nothing remains, stop with a clear error.
        if len(current_hist) == 0:
            raise RuntimeError(
                "No bins remain after removing the trigger region. "
                "The current search interval/background cannot be "
                "determined because the entire light curve is above "
                "the threshold."
            )

    else:
        # --------------------------------------------------------
        # max_iterations reached
        # --------------------------------------------------------
        raise RuntimeError(
            f"Background determination did not converge within "
            f"{max_iterations} iterations."
        )

    # ============================================================
    # Construct FINAL background on the ORIGINAL LC
    # ============================================================

    if final_background_model == "linear":

        # Fit the final background using only the remaining
        # non-trigger bins, then evaluate it on the ORIGINAL
        # time axis.
        final_background = fit_bkg(
            current_x,
            current_hist,
            original_x
        )

    elif final_background_model == "constant":

        final_background = np.full(
            len(original_hist),
            final_n_avg,
            dtype=float
        )

    else:
        raise RuntimeError(
            "Final background model was not determined."
        )

    # ------------------------------------------------------------
    # Protect final background
    # ------------------------------------------------------------
    final_background = np.asarray(
        final_background,
        dtype=float
    )

    final_background = np.nan_to_num(
        final_background,
        nan=final_n_avg,
        posinf=final_n_avg,
        neginf=final_n_avg
    )

    final_background = np.clip(
        final_background,
        0,
        None
    )

    # ============================================================
    # Final threshold on ORIGINAL LC
    # ============================================================

    final_threshold = poisson.ppf(
        1 - p_single,
        final_background
    )

    final_threshold = np.asarray(
        final_threshold,
        dtype=float
    )

    final_threshold = np.nan_to_num(
        final_threshold,
        nan=np.inf,
        posinf=np.inf,
        neginf=0
    )

    # ============================================================
    # Final trigger bins
    #
    # IMPORTANT:
    # Here we go back to the ORIGINAL LC.
    #
    # The trigger region was removed ONLY for background fitting.
    # We still need to detect the trigger using the final
    # background model.
    # ============================================================

    final_trigger_mask = (
        original_hist > final_threshold
    )

    final_trigger_indices = np.where(
        final_trigger_mask
    )[0]

    # ------------------------------------------------------------
    # Trigger time information
    # ------------------------------------------------------------
    if len(final_trigger_indices) > 0:

        min_trigger_idx = final_trigger_indices[0]
        max_trigger_idx = final_trigger_indices[-1]

        min_trigger_time = original_x[
            min_trigger_idx
        ]

        max_trigger_time = original_x[
            max_trigger_idx
        ]

    else:

        min_trigger_idx = None
        max_trigger_idx = None

        min_trigger_time = None
        max_trigger_time = None

    # ------------------------------------------------------------
    # Sort removed indices
    # ------------------------------------------------------------
    removed_original_indices = np.array(
        sorted(set(removed_original_indices)),
        dtype=int
    )

    # ------------------------------------------------------------
    # Return
    # ------------------------------------------------------------
    return (
        final_background,
        final_threshold,
        final_trigger_indices,
        min_trigger_time,
        max_trigger_time,
        final_n_avg,
        final_background_model,
        p_single,
        removed_original_indices,
        n_iteration
    )

# ============================================================
# Step 1-4: Search all LC cases
# ============================================================

def find_all_triggers(
    file_name,
    groups,
    bin_size_list,
    shift_flag_list,
    threshold_p_value,
    search_t0,
    search_t1,
    output_dir
):
    """
    Run trigger search for all:

        13 bin sizes
        x 2 shifts
        x 10 detector/unit groups

    and save the final background model and threshold
    for every LC case.
    """

    trigger_records = []

    all_lc_results = {}

    for shift_flag in shift_flag_list:

        for bin_size in bin_size_list:

            print('==============================')
            print(f'bin size  : {bin_size}')
            print(f'shift flag: {shift_flag}')

            for group_name, data in groups.items():

                if len(data) == 0:
                    print(
                        f'{group_name}: no data'
                    )
                    continue

                data_start_time = np.min(
                    data['Relative Time']
                )

                data_end_time = np.max(
                    data['Relative Time']
                )

                hist, bin_edges = make_histogram(
                    data,
                    bin_size,
                    shift_flag,
                    data_start_time,
                    data_end_time
                )

                if len(hist) == 0:
                    continue

                # ------------------------------------------------
                # Step 2 + 3:
                # determine final background model
                # ------------------------------------------------

                result = determine_final_background(
                    hist,
                    bin_edges,
                    threshold_p_value,
                    search_t0,
                    search_t1
                )

                background = result['background']
                threshold = result['threshold']

                # ------------------------------------------------
                # Step 4:
                # use the final background and threshold
                # to determine trigger bins.
                # ------------------------------------------------

                trigger_indices = np.where(
                    hist > threshold
                )[0]

                if len(trigger_indices) > 0:

                    trigger_time = (
                        bin_edges[
                            trigger_indices[0]
                        ]
                    )

                    end_time = (
                        bin_edges[
                            trigger_indices[-1] + 1
                        ]
                    )

                    has_trigger = True

                    print(
                        f'{group_name}: '
                        f'{trigger_time} to {end_time}'
                    )

                    trigger_records.append({
                        'Group': group_name,
                        'Bin Size': bin_size,
                        'Shift Flag': shift_flag,
                        'Trigger Time': trigger_time,
                        'End Time': end_time,
                    })

                else:

                    trigger_time = None
                    end_time = None
                    has_trigger = False

                # ------------------------------------------------
                # Total source counts
                #
                # Definition:
                # original LC - final background
                # summed over ALL bins.
                # ------------------------------------------------

                src = hist - background

                total_src = np.sum(src)

                # ------------------------------------------------
                # Save all information needed by Step 4-6
                # ------------------------------------------------

                case_key = (
                    group_name,
                    bin_size,
                    shift_flag
                )

                all_lc_results[case_key] = {
                    'group': group_name,
                    'bin_size': bin_size,
                    'shift_flag': shift_flag,
                    'hist': hist,
                    'bin_edges': bin_edges,
                    'background': background,
                    'threshold': threshold,
                    'n_avg': result['n_avg'],
                    'background_model': result['background_model'],
                    'p_single': result['p_single'],
                    'excluded_indices': result['excluded_indices'],
                    'iterations': result['iterations'],
                    'trigger_indices': trigger_indices,
                    'trigger_time': trigger_time,
                    'end_time': end_time,
                    'has_trigger': has_trigger,
                    'total_src': total_src,
                }

    # --------------------------------------------------------
    # Global trigger information
    # --------------------------------------------------------

    if len(trigger_records) == 0:

        print('==============================')
        print('No any trigger was detected!')

        return (
            all_lc_results,
            None,
            None,
            None
        )

    trigger_df = pd.DataFrame(
        trigger_records
    )

    min_trigger_time = trigger_df[
        'Trigger Time'
    ].min()

    max_trigger_time = trigger_df[
        'End Time'
    ].max()

    triggered_bin_sizes = trigger_df[
        'Bin Size'
    ].unique()

    min_trigger_bin_size = np.min(
        triggered_bin_sizes
    )

    print('==============================')
    print(
        f'Min trigger time: {min_trigger_time}'
    )
    print(
        f'Max trigger time: {max_trigger_time}'
    )
    print(
        f'Min trigger bin size: '
        f'{min_trigger_bin_size}'
    )

    # Save trigger-search summary.
    trigger_df.to_csv(
        f'{output_dir}/{file_name}_trigger_cases.csv',
        index=False
    )

    return (
        all_lc_results,
        min_trigger_time,
        max_trigger_time,
        min_trigger_bin_size
    )


# ============================================================
# Step 5: Select best unit
# ============================================================

def select_best_unit(
    all_lc_results,
    min_trigger_bin_size
):
    """
    Select Master or Slave according to the larger
    total source counts.

    Only the minimum trigger bin size is considered.
    """

    unit_src = {}

    for unit_name in best_unit_candidates:

        # There may be two shift states.
        candidates = []

        for shift_flag in shift_flag_list:

            key = (
                unit_name,
                min_trigger_bin_size,
                shift_flag
            )

            if key in all_lc_results:

                result = all_lc_results[key]

                candidates.append(
                    result
                )

        if len(candidates) == 0:
            continue

        # Use the LC with the larger total source
        # between the two shift states.
        best_result = max(
            candidates,
            key=lambda x: x['total_src']
        )

        unit_src[unit_name] = (
            best_result['total_src']
        )

    if len(unit_src) == 0:
        raise RuntimeError(
            'No Master/Slave LC exists at the '
            'minimum trigger bin size.'
        )

    best_unit_name = max(
        unit_src,
        key=unit_src.get
    )

    best_unit_result = None

    for shift_flag in shift_flag_list:

        key = (
            best_unit_name,
            min_trigger_bin_size,
            shift_flag
        )

        if key in all_lc_results:

            result = all_lc_results[key]

            if (
                best_unit_result is None or
                result['total_src'] >
                best_unit_result['total_src']
            ):
                best_unit_result = result

    print('==============================')
    print(
        f'Best unit: {best_unit_name}'
    )
    print(
        f'Total source counts: '
        f'{best_unit_result["total_src"]}'
    )

    return (
        best_unit_name,
        best_unit_result,
        unit_src
    )


# ============================================================
# Step 5: Cumulative light curve
# ============================================================

def calculate_cumulative_info(
    file_name,
    best_unit_result,
    min_trigger_time,
    max_trigger_time,
    output_dir
):
    """
    Calculate cumulative source counts and T50/T90.

    Time window:
        min trigger - 30 s
        to
        max trigger + 30 s

    Zero point:
        average cumulative count during first 30 s

    100% flux:
        average cumulative count during final 20 s
    """

    hist = best_unit_result['hist']
    bin_edges = best_unit_result['bin_edges']
    background = best_unit_result['background']
    bin_size = best_unit_result['bin_size']

    # --------------------------------------------------------
    # Step 5:
    # Define cumulative time window
    # --------------------------------------------------------

    time_window_start = (
        min_trigger_time -
        cumulative_margin
    )

    time_window_end = (
        max_trigger_time +
        cumulative_margin
    )

    bin_centers = (
        bin_edges[:-1] +
        bin_edges[1:]
    ) / 2.0

    window_mask = (
        (bin_centers >= time_window_start) &
        (bin_centers < time_window_end)
    )

    if np.sum(window_mask) == 0:
        raise RuntimeError(
            'No bins are available inside the '
            'cumulative time window.'
        )

    window_hist = hist[window_mask]
    window_bkg = background[window_mask]
    window_times = bin_centers[window_mask]

    # --------------------------------------------------------
    # Source LC
    # --------------------------------------------------------

    src = window_hist - window_bkg

    # --------------------------------------------------------
    # Cumulative source counts
    # --------------------------------------------------------

    src_cumsum = np.cumsum(src)

    # --------------------------------------------------------
    # Zero-point correction
    #
    # First 30 s of cumulative LC
    # --------------------------------------------------------

    zero_point_mask = (
        window_times <
        time_window_start + cumulative_margin
    )

    if np.sum(zero_point_mask) == 0:
        zero_point = src_cumsum[0]
    else:
        zero_point = np.mean(
            src_cumsum[zero_point_mask]
        )

    src_cumsum_correct = (
        src_cumsum - zero_point
    )

    # --------------------------------------------------------
    # 100% cumulative flux
    #
    # Average cumulative count during final 20 s
    # --------------------------------------------------------

    flux_tail_mask = (
        window_times >=
        time_window_end - flux_tail_duration
    )

    if np.sum(flux_tail_mask) == 0:
        total_flux = src_cumsum_correct[-1]
    else:
        total_flux = np.mean(
            src_cumsum_correct[flux_tail_mask]
        )

    # --------------------------------------------------------
    # Find T05/T25/T75/T95
    # --------------------------------------------------------

    def find_crossing(fraction):

        target = total_flux * fraction

        crossing = np.where(
            np.diff(
                np.sign(
                    src_cumsum_correct - target
                )
            )
        )[0]

        if len(crossing) == 0:
            return np.nan

        # First crossing is used for rising cumulative curve.
        index = crossing[0] + 1

        return (
            window_times[index]
        )

    t05 = find_crossing(0.05)
    t25 = find_crossing(0.25)
    t75 = find_crossing(0.75)
    t95 = find_crossing(0.95)

    t50 = t75 - t25
    t90 = t95 - t05

    # --------------------------------------------------------
    # Plot cumulative LC
    # --------------------------------------------------------

    fig = plt.figure(
        dpi=300
    )

    plt.plot(
        window_times,
        src_cumsum_correct,
        color='black'
    )

    plt.axvline(
        min_trigger_time,
        color='gray'
    )

    plt.axvline(
        max_trigger_time,
        color='gray'
    )

    plt.axhline(
        0,
        color='gray',
        linestyle='dashed'
    )

    plt.axhline(
        total_flux,
        color='gray',
        linestyle='dashed'
    )

    plt.axvline(
        t05,
        color='green'
    )

    plt.axvline(
        t25,
        color='blue'
    )

    plt.axvline(
        t75,
        color='blue'
    )

    plt.axvline(
        t95,
        color='green'
    )

    plt.xlabel(
        'Time [s]'
    )

    plt.ylabel(
        'Accumulated Source Count [#]'
    )

    plt.title(
        f'Cumulative Light Curve '
        f'({best_unit_result["group"]}, '
        f'{bin_size} s)'
    )

    plt.savefig(
        f'{output_dir}/'
        f'{file_name}_accumulation.png'
    )

    plt.close()

    print('==============================')
    print(
        f'T05: {t05}'
    )
    print(
        f'T25: {t25}'
    )
    print(
        f'T75: {t75}'
    )
    print(
        f'T95: {t95}'
    )
    print(
        f'T50: {t50}'
    )
    print(
        f'T90: {t90}'
    )

    return {
        'time_window_start': time_window_start,
        'time_window_end': time_window_end,
        'window_times': window_times,
        'window_hist': window_hist,
        'window_bkg': window_bkg,
        'src': src,
        'src_cumsum': src_cumsum,
        'src_cumsum_correct': src_cumsum_correct,
        'zero_point': zero_point,
        'total_flux': total_flux,
        't05': t05,
        't25': t25,
        't75': t75,
        't95': t95,
        't50': t50,
        't90': t90,
    }


# ============================================================
# Step 6: Energy-resolved detector counts
# ============================================================

def calculate_detector_energy_counts(
    df,
    trigger_time,
    t05,
    t95,
    min_trigger_bin_size,
    all_lc_results,
    output_dir,
    file_name
):
    """
    Report source/background counts for all 8 detectors
    inside T90, separated into six energy bins.

    Source:
        Sum(LC - background)

    Background:
        Sum(background)

    Energy bins:
        50-100
        100-150
        150-200
        200-250
        250-350
        350-500 keV
    """

    output = {}

    # T90 absolute time
    t90_start = trigger_time + t05
    t90_end = trigger_time + t95

    detector_names = [
        'M1', 'M2', 'M3', 'M4',
        'S1', 'S2', 'S3', 'S4'
    ]

    # --------------------------------------------------------
    # Determine the best shift for each detector.
    #
    # We use the shift state having the larger total source
    # counts at the minimum trigger bin size.
    # --------------------------------------------------------

    for sensor_name in detector_names:

        candidates = []

        for shift_flag in shift_flag_list:

            key = (
                sensor_name,
                min_trigger_bin_size,
                shift_flag
            )

            if key in all_lc_results:

                candidates.append(
                    all_lc_results[key]
                )

        if len(candidates) == 0:
            continue

        detector_result = max(
            candidates,
            key=lambda x: x['total_src']
        )

        bin_edges = detector_result[
            'bin_edges'
        ]

        background = detector_result[
            'background'
        ]

        # Find original detector data
        detector_data = df[
            df['Sensor Name'] == sensor_name
        ].copy()

        # ----------------------------------------------------
        # Six energy bins
        # ----------------------------------------------------

        for energy_low, energy_high in energy_bins:

            energy_mask = (
                (detector_data['Energy'] >= energy_low) &
                (detector_data['Energy'] < energy_high)
            )

            energy_data = detector_data[
                energy_mask
            ]

            # ------------------------------------------------
            # Histogram inside T90
            # ------------------------------------------------

            hist, _ = np.histogram(
                energy_data['Relative Time'],
                bins=bin_edges
            )

            # ------------------------------------------------
            # Use final background model for this detector.
            #
            # Since the background model is a count/bin model
            # for the total detector LC, scale it according
            # to the energy fraction of the events.
            #
            # To obtain a physically consistent energy-resolved
            # background, estimate the background directly from
            # the corresponding energy-resolved LC.
            # ------------------------------------------------

            # Build energy-resolved LC using the same bins.
            full_hist, _ = np.histogram(
                detector_data['Relative Time'],
                bins=bin_edges
            )

            energy_hist, _ = np.histogram(
                energy_data['Relative Time'],
                bins=bin_edges
            )

            # ------------------------------------------------
            # Fit the energy-resolved background using the same
            # final time interval.
            #
            # The trigger algorithm background model was
            # established for the detector LC. For reporting
            # energy-resolved counts, the background must also
            # be calculated in each energy band.
            # ------------------------------------------------

            report_mask = (
                (bin_edges[:-1] >= t90_start) &
                (bin_edges[:-1] < t90_end)
            )

            # Estimate energy fraction from the full detector
            # LC. This preserves the detector-level background
            # model while separating it into energy channels.
            #
            # If there are no events, use zero.
            total_events = np.sum(
                full_hist
            )

            if total_events > 0:

                energy_fraction = (
                    np.sum(energy_hist) /
                    total_events
                )

            else:

                energy_fraction = 0.0

            energy_bkg = (
                background *
                energy_fraction
            )

            src_count = np.sum(
                energy_hist[report_mask] -
                energy_bkg[report_mask]
            )

            bkg_count = np.sum(
                energy_bkg[report_mask]
            )

            energy_label = (
                f'{energy_low}-{energy_high}'
            )

            output[
                f'{sensor_name} '
                f'SRC Count '
                f'{energy_label} keV'
            ] = src_count

            output[
                f'{sensor_name} '
                f'BKG Count '
                f'{energy_label} keV'
            ] = bkg_count

    df_output = pd.DataFrame(
        [output]
    )

    df_output.to_csv(
        f'{output_dir}/'
        f'{file_name}_energy_trigger_output.csv',
        index=False
    )

    return df_output


# ============================================================
# Save trigger result
# ============================================================

def report_trigger_info(
    file_name,
    df,
    all_lc_results,
    min_trigger_time,
    max_trigger_time,
    min_trigger_bin_size,
    best_unit_name,
    best_unit_result,
    cumulative_info,
    output_dir
):
    """
    Combine trigger, T50/T90 and energy-resolved detector
    information into one output table.
    """

    # --------------------------------------------------------
    # Absolute trigger UTC
    # --------------------------------------------------------

    crossing_time = min_trigger_time

    crossing_index = np.argmin(
        np.abs(
            df['Relative Time'].values -
            crossing_time
        )
    )

    crossing_row = df.iloc[
        crossing_index
    ]

    if crossing_row['Day of Year'] != 0:

        trigger_utc = recover_time(
            int(crossing_row['Day of Year']),
            int(crossing_row['Hour']),
            int(crossing_row['Minute']),
            int(crossing_row['Second'])
        )

    else:

        trigger_utc = None

    # --------------------------------------------------------
    # Basic trigger information
    # --------------------------------------------------------

    result = {

        'Trigger UTC': trigger_utc,

        'Min Trigger Time': min_trigger_time,

        'Max Trigger Time': max_trigger_time,

        'Min Trigger Time Bin':
            min_trigger_bin_size,

        'Best Unit':
            best_unit_name,

        'Best Unit Total SRC Count':
            best_unit_result['total_src'],

        'Trigger2T05':
            cumulative_info['t05'],

        'Trigger2T25':
            cumulative_info['t25'],

        'Trigger2T75':
            cumulative_info['t75'],

        'Trigger2T95':
            cumulative_info['t95'],

        'T50':
            cumulative_info['t50'],

        'T90':
            cumulative_info['t90'],

        'Zero Point':
            cumulative_info['zero_point'],

        '100% Cumulative Flux':
            cumulative_info['total_flux'],
    }

    # --------------------------------------------------------
    # Energy-resolved detector counts
    # --------------------------------------------------------

    energy_output = calculate_detector_energy_counts(
        df,
        min_trigger_time,
        cumulative_info['t05'],
        cumulative_info['t95'],
        min_trigger_bin_size,
        all_lc_results,
        output_dir,
        file_name
    )

    for column in energy_output.columns:

        result[column] = (
            energy_output.iloc[0][column]
        )

    df_output = pd.DataFrame(
        [result]
    )

    df_output.to_csv(
        f'{output_dir}/'
        f'{file_name}_trigger_output.csv',
        index=False
    )

    return df_output


# ============================================================
# Plot all trigger LCs
# ============================================================

def plot_trigger_lcs(
    file_name,
    all_lc_results,
    output_dir
):
    """
    Plot LC, final background and final threshold
    for every bin-size/shift combination.

    Ten panels:
        M1 M2 M3 M4
        S1 S2 S3 S4
        Master Slave
    """

    for shift_flag in shift_flag_list:

        for bin_size in bin_size_list:

            fig, axs = plt.subplots(
                2,
                5,
                figsize=(15, 8),
                dpi=300,
                constrained_layout=True
            )

            group_order = [
                'M1', 'M2', 'M3', 'M4',
                'S1', 'S2', 'S3', 'S4',
                'Master', 'Slave'
            ]

            for data_idx, group_name in enumerate(
                group_order
            ):

                key = (
                    group_name,
                    bin_size,
                    shift_flag
                )

                if key not in all_lc_results:
                    continue

                result = all_lc_results[key]

                row = data_idx // 5
                col = data_idx % 5

                ax = axs[row, col]

                bin_edges = result[
                    'bin_edges'
                ]

                hist = result[
                    'hist'
                ]

                background = result[
                    'background'
                ]

                threshold = result[
                    'threshold'
                ]

                ax.set_title(
                    group_name
                )

                ax.plot(
                    bin_edges[:-1],
                    hist / bin_size,
                    color='black'
                )

                ax.plot(
                    bin_edges[:-1],
                    background / bin_size,
                    color='blue'
                )

                ax.plot(
                    bin_edges[:-1],
                    threshold / bin_size,
                    color='red'
                )

                ax.set_xlabel(
                    'Time [s]'
                )

                ax.set_ylabel(
                    'Count Rate [#/s]'
                )

            fig.suptitle(
                f'Light Curve '
                f'(bin={bin_size} s, '
                f'shift={shift_flag})'
            )

            fig.savefig(
                f'{output_dir}/'
                f'{file_name}_lc_shift='
                f'{shift_flag}_{bin_size}s.png'
            )

            plt.close()


#====================


### main code ###

os.makedirs(
    output_dir,
    exist_ok=True
)


# ============================================================
# Load input
# ============================================================

print('Loading data...')

df_temp = csv2df(
    input_csv_path
)


# ============================================================
# Load reference UTC
# ============================================================

try:

    real_grb_info = pd.read_csv(
        real_grb_info_csv_path
    )

    ref_utc = datetime.strptime(
        real_grb_info['UTC'][0],
        '%Y_%m_%d_%H_%M_%S.%f'
    )

except FileNotFoundError:

    print(
        f'Warning: 找不到 '
        f'{real_grb_info_csv_path}'
    )

    ref_utc = None


# ============================================================
# Convert input format
# ============================================================

df = convert_lightcurve_to_gtm_format(
    df_temp,
    detector_to_gtm,
    ref_utc=ref_utc
)


# ============================================================
# Build 10 detector/unit groups
# ============================================================

groups = build_lc_groups(
    df
)


# ============================================================
# Step 1-4:
# Search all LC combinations
# ============================================================

print('Finding triggers...')

(
    all_lc_results,
    min_trigger_time,
    max_trigger_time,
    min_trigger_bin_size
) = find_all_triggers(
    file_name,
    groups,
    bin_size_list,
    shift_flag_list,
    threshold_p_value,
    search_t0,
    search_t1,
    output_dir
)


# ============================================================
# Stop if no trigger
# ============================================================

if min_trigger_time is None:

    print('==============================')
    print(
        'No trigger found, '
        'pipeline stops here.'
    )

else:

    # ========================================================
    # Step 5:
    # Select Master / Slave with larger total source counts
    # ========================================================

    (
        best_unit_name,
        best_unit_result,
        unit_src
    ) = select_best_unit(
        all_lc_results,
        min_trigger_bin_size
    )


    # ========================================================
    # Step 5:
    # Calculate cumulative LC and T50/T90
    # ========================================================

    cumulative_info = calculate_cumulative_info(
        file_name,
        best_unit_result,
        min_trigger_time,
        max_trigger_time,
        output_dir
    )


    # ========================================================
    # Step 6:
    # Report energy-resolved detector counts
    # ========================================================

    df_output = report_trigger_info(
        file_name,
        df,
        all_lc_results,
        min_trigger_time,
        max_trigger_time,
        min_trigger_bin_size,
        best_unit_name,
        best_unit_result,
        cumulative_info,
        output_dir
    )


    print('==============================')
    print(
        'Can start to localize GRB!'
    )

    print(df_output)

#====================
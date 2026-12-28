#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Convert a simulated light curve (Time, Detector, Energy) into the decoder output
format read by the Find Trigger tab, so simulations can be run through the GUI.

Detector numbering of the simulation: 1..8 = NN, NP, NT, NB, PN, PP, PT, PB.
Time and Energy are copied as text, unchanged, so they are parsed to exactly the
same floating-point values as in the original file.

With --attitude, the attitude and position of the simulation
(better_trigger_localize/1.input/satellite_attitude_*.csv: Time, Qw, Qx, Qy, Qz,
ECIx, ECIy, ECIz) are written to Q1..Q4 and X, Y, Z of every event, taken from the
row nearest in time (as the research script does). Without it, X = Y = Z = 0 and
Q = (1, 0, 0, 0), so Report Location cannot draw the Earth.

Usage:
    python GTM_SDC_Sim_To_GUI_CSV.py <lightcurve.csv> <output_science_pipeline.csv>
        [--utc 2026_05_03_16_46_01.434683] [--attitude satellite_attitude.csv]
"""

import argparse
from datetime import datetime

import numpy as np
import pandas as pd

from GTM_SDC_UI_Controller_Localizer_Find_Backend import DETECTOR_TO_GUI, SENSOR_NAMES


# Attitude columns of the simulation -> decoder output columns
# (same mapping as ATTITUDE_COLUMN_MAP in GTM_SDC_UI_Controller_Localizer_Localize_Backend.py)
ATTITUDE_TO_GUI = {'Qw': 'Q1', 'Qx': 'Q2', 'Qy': 'Q3', 'Qz': 'Q4', 'ECIx': 'X', 'ECIy': 'Y', 'ECIz': 'Z'}


def nearest_attitude(attitude_csv, event_time):
    """Attitude columns (as text) of the row nearest in time to each event.
    Same choice as np.abs(attitude['Time'] - t).argmin() (the earlier row on a tie)."""
    attitude = pd.read_csv(attitude_csv, dtype=str)
    missing = [c for c in ['Time'] + list(ATTITUDE_TO_GUI) if c not in attitude.columns]
    if missing:
        raise ValueError(f'{attitude_csv} is missing column(s): {", ".join(missing)}')
    att_time = attitude['Time'].astype(float).to_numpy()
    order = np.argsort(att_time, kind='stable')
    sorted_time = att_time[order]
    right = np.clip(np.searchsorted(sorted_time, event_time), 1, len(sorted_time) - 1) if len(sorted_time) > 1 \
        else np.zeros(len(event_time), dtype=int)
    left = np.maximum(right - 1, 0)
    pick = np.where(np.abs(event_time - sorted_time[left]) <= np.abs(sorted_time[right] - event_time), left, right)
    rows = attitude.iloc[order[pick]].reset_index(drop=True)
    return {gui: rows[name].to_numpy() for name, gui in ATTITUDE_TO_GUI.items()}


def convert(lightcurve_csv, output_csv, utc=None, attitude_csv=None):
    sim = pd.read_csv(lightcurve_csv, dtype=str)
    det_name = sim['Detector'].astype(int).map(lambda d: SENSOR_NAMES[d - 1])
    gui_name = det_name.map(DETECTOR_TO_GUI)

    if utc is not None:
        t0 = datetime.strptime(utc, '%Y_%m_%d_%H_%M_%S.%f')
        doy, hour, minute, second = t0.timetuple().tm_yday, t0.hour, t0.minute, t0.second
    else:
        doy = hour = minute = second = 0

    if attitude_csv is not None:
        attitude = nearest_attitude(attitude_csv, sim['Time'].astype(float).to_numpy())
    else:
        attitude = {'X': '0', 'Y': '0', 'Z': '0', 'Q1': '1', 'Q2': '0', 'Q3': '0', 'Q4': '0'}

    out = pd.DataFrame({
        'GTM ID': gui_name.str.startswith('M').map({True: '0', False: '1'}),
        'Day of Year': str(doy), 'Hour': str(hour), 'Minute': str(minute), 'Second': str(second),
        'Subsecond': '0',
        **{c: attitude[c] for c in ('X', 'Y', 'Z', 'Q1', 'Q2', 'Q3', 'Q4')},
        'ADC': sim['Energy'],
        'Relative Time': sim['Time'],
        'Sensor Name': gui_name,
    })
    out.to_csv(output_csv, index=False)
    return output_csv


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('lightcurve_csv')
    parser.add_argument('output_csv')
    parser.add_argument('--utc', default=None)
    parser.add_argument('--attitude', default=None, help='satellite_attitude_*.csv of the simulation')
    args = parser.parse_args()
    print(convert(args.lightcurve_csv, args.output_csv, args.utc, args.attitude))

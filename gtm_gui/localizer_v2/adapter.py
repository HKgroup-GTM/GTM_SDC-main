#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Convert the decoder output (<file>_science_pipeline.csv) into the per-detector
arrays used by trigger_core, and provide the Trigger UTC / attitude look-ups.

For now the ADC column is taken as energy in keV (energy calibration will be
added before the Localizer later). Gain is ignored.
"""

import os
import re
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from .trigger_core import SENSOR_NAMES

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
    """Keep events with t0 <= Relative Time <= t1 (same rule as the old backend)."""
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

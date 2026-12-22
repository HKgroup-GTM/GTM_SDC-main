#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Convert a simulated light curve (Time, Detector, Energy) into the decoder output
format read by the Find Trigger tab, so simulations can be run through the GUI.

Detector numbering of the simulation: 1..8 = NN, NP, NT, NB, PN, PP, PT, PB.
Time and Energy are copied as text, unchanged, so they are parsed to exactly the
same floating-point values as in the original file.

Usage:
    python GTM_SDC_Sim_To_GUI_CSV.py <lightcurve.csv> <output_science_pipeline.csv>
        [--utc 2026_05_03_16_46_01.434683]
"""

import argparse
from datetime import datetime

import pandas as pd

from GTM_SDC_UI_Controller_Localizer_Find_Backend import DETECTOR_TO_GUI, SENSOR_NAMES


def convert(lightcurve_csv, output_csv, utc=None):
    sim = pd.read_csv(lightcurve_csv, dtype=str)
    det_name = sim['Detector'].astype(int).map(lambda d: SENSOR_NAMES[d - 1])
    gui_name = det_name.map(DETECTOR_TO_GUI)

    if utc is not None:
        t0 = datetime.strptime(utc, '%Y_%m_%d_%H_%M_%S.%f')
        doy, hour, minute, second = t0.timetuple().tm_yday, t0.hour, t0.minute, t0.second
    else:
        doy = hour = minute = second = 0

    out = pd.DataFrame({
        'GTM ID': gui_name.str.startswith('M').map({True: '0', False: '1'}),
        'Day of Year': str(doy), 'Hour': str(hour), 'Minute': str(minute), 'Second': str(second),
        'Subsecond': '0',
        'X': '0', 'Y': '0', 'Z': '0', 'Q1': '1', 'Q2': '0', 'Q3': '0', 'Q4': '0',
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
    args = parser.parse_args()
    print(convert(args.lightcurve_csv, args.output_csv, args.utc))

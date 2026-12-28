#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Created on Sun Sep  3 10:34:31 2023

@author: jillianwu

Backend of Report Location in the Localizer tab: GRB localization from the
Find Trigger output (<input>_trigger_output.csv).

Ported from better_trigger_localize/3.plot_location_for_thesis_appendix.py
(version 2026/10/5) and better_trigger_localize/localization_functions.py.
Every numerical step is kept identical to those scripts; only the following were changed:
  - module-level script -> run_localization() function, no hard-coded file names
  - ground-truth inputs and outputs (real_grb_info, real_*) removed
  - counts are read by column name instead of column position
    (same values as the research script for the 50-300 keV main band)
  - attitude columns of the GUI trigger output (Q1..Q4, X, Y, Z) are mapped to
    the names used by the research script (Qw..Qz, ECIx..ECIz), see ATTITUDE_COLUMN_MAP
  - the Sun is placed at the Trigger UTC instead of a fixed date (fixed date as fallback)
  - a zoom-in sky map is added, and plots can be drawn in a light or dark style
  - contour paths are read without matplotlib's removed ContourSet.collections

This module has no Qt dependency; progress and log messages go through callbacks.
"""

### package ###
import os
from datetime import datetime

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')  # off-screen rendering, safe to call from a worker thread
import matplotlib.pyplot as plt
from matplotlib.colors import ListedColormap
from matplotlib.lines import Line2D
from matplotlib.path import Path

from pyquaternion import Quaternion

from skyfield.positionlib import Geocentric
from skyfield.api import load, Distance, wgs84

from astropy import units
from astropy.time import Time
from astropy.coordinates import get_sun, SkyCoord
#====================

### settings (same values as the research script) ###
N_UNIT = 4  # M1-M4 or S1-S4
DETECTORS = ['NN', 'NP', 'NT', 'NB', 'PN', 'PP', 'PT', 'PB']
UNIT_DETECTORS = {'master': DETECTORS[4:], 'slave': DETECTORS[:4]}

# The response tables are made from counts in 50-300 keV, so the trigger output
# must use this main energy band.
MAIN_ENERGY_BAND = (50, 300)  # keV

# Effective area (response) tables, one per spectrum type and unit.
# Columns: X_TASA, Y_TASA, Z_TASA, NN, NP, NT, NB, PN, PP, PT, PB
TABLE_DIR = os.path.dirname(os.path.abspath(__file__))
SPECTRUM_TYPES = ['Medium', 'Hard', 'Soft']  # fit_table = index + 1
TABLE_FILE = 'Big_table_GTM_ver4_{spectrum}_{unit}.csv'
# Columns of the unit's own 4 detectors in the table
TABLE_VALUE_COLUMNS = {'master': slice(7, 7 + N_UNIT), 'slave': slice(3, 3 + N_UNIT)}

# Attitude / orbit columns: research-script name -> column of the GUI trigger output.
# NOT YET CONFIRMED against the ICD: the order of the quaternion components (which of
# Q1..Q4 is the scalar part) and the units of Q1..Q4 and X, Y, Z. The values are used
# as they are, like the research script does with the simulated attitude
# (unit quaternion; ECI position in km).
ATTITUDE_COLUMN_MAP = {
    'Qw': 'Q1', 'Qx': 'Q2', 'Qy': 'Q3', 'Qz': 'Q4',
    'ECIx': 'X', 'ECIy': 'Y', 'ECIz': 'Z',
}

# Used for the Sun when the Trigger UTC cannot be read (the research script always uses it)
FALLBACK_TIME = '2024_02_07_00_00_00.000000'
TRIGGER_UTC_FORMAT = '%Y-%m-%d %H:%M:%S.%f'

# Delta chi-square of the 1, 2, 3 sigma contours for 2 parameters (Numerical Recipes)
DELTA_CHI2_LEVELS = [2.3, 6.18, 11.8]

DEFAULT_DPI = 400
PLOT_STYLES = {'light': ('default', 'black'), 'dark': ('dark_background', 'white')}  # style, foreground
DEFAULT_PLOT_STYLE = 'light'

# HSL from 270deg, 100% & 50% to 270deg, 100% & 100%
_cmap = np.zeros([256, 4])
_cmap[:, 0] = np.linspace(128/256, 255/256, 256)  # R start to end
_cmap[:, 1] = np.linspace(0/256  , 255/256, 256)  # G start to end
_cmap[:, 2] = np.linspace(255/256, 255/256, 256)  # B start to end
_cmap[:, 3] = np.flip(np.linspace(0.9, 0.9, 256))  # A start to end
CHI2_CMAP = ListedColormap(_cmap)  # light style (research script)

# Dark style: fluorescent purple that fades out (more transparent) towards the 3-sigma level
_cmap_dark = np.zeros([256, 4])
_cmap_dark[:, 0] = np.linspace(170/255, 225/255, 256)  # R: vivid violet -> light violet
_cmap_dark[:, 1] = np.linspace(0/255  , 140/255, 256)  # G
_cmap_dark[:, 2] = np.linspace(255/255, 255/255, 256)  # B
# A: opaque at the best fit -> transparent at 3 sigma. It falls off quickly because the
# dense, overlapping table points add up their opacity.
_cmap_dark[:, 3] = 0.9 * (1 - np.linspace(0, 1, 256))**2.5 + 0.02
CHI2_CMAP_DARK = ListedColormap(_cmap_dark)
CHI2_CMAPS = {'light': CHI2_CMAP, 'dark': CHI2_CMAP_DARK}


class LocalizationError(RuntimeError):
    """Raised when the input cannot be used for localization."""


#====================
### functions copied from better_trigger_localize/localization_functions.py ###
def cartesian2spherical(input_x, input_y, input_z):
    output_theta = np.arctan2(np.sqrt(input_x**2 + input_y**2), input_z) * (180/np.pi)  # always work
    output_phi   = np.arctan2(input_y, input_x) * (180/np.pi)
    return np.array([output_theta, output_phi])  # [deg]


def eci2equatorial(input_x, input_y, input_z):
    output_ra  = np.mod(np.arctan2(input_y, input_x) * (180/np.pi), 360)  # phi in 0 to 360
    output_dec = np.arctan2(input_z, np.sqrt(input_x**2 + input_y**2)) * (180/np.pi)  # theta in -90 to 90
    return output_ra, output_dec  # [deg]


def wrap_ra_to_center(ra_deg, center_deg):
    """Rotate RA so that center_deg becomes the center at 0, result is in [-180, 180]."""
    return ((ra_deg - center_deg + 180) % 360) - 180


def points_inside_outer_contour(contour, table_ra, table_dec, table_value):
    """
    Points inside the outermost contour level (same as
    localization_functions.save_points_inside_outer_contour, which reads the level's
    path through the removed ContourSet.collections). Returns a DataFrame, or None
    if the level has no contour path.
    """
    points = np.column_stack((
        table_ra * (np.pi/180) - np.pi,
        table_dec * (np.pi/180)
    ))
    level_path = contour.get_paths()[-1]  # outermost (last) level, e.g. 3-sigma
    if len(level_path.vertices) == 0:
        return None
    # As in the research script, all vertices of the level form one polygon
    polygon = Path(level_path.vertices)
    inside_mask = polygon.contains_points(points)
    return pd.DataFrame({
        'ra_deg': table_ra[inside_mask],
        'dec_deg': table_dec[inside_mask],
        'chi_squared': table_value[inside_mask],
    })


#====================
### functions from the research script ###
def calc_chi2(src_count, total_count, effective_area_table_value):
    src_count_mesh, _ = np.meshgrid(src_count, np.arange(len(effective_area_table_value)))
    total_count_mesh, _ = np.meshgrid(total_count, np.arange(len(effective_area_table_value)))

    n = np.sum(src_count_mesh * effective_area_table_value / (total_count_mesh + (total_count_mesh - src_count_mesh)), 1) / \
        np.sum(effective_area_table_value**2 / (total_count_mesh + (total_count_mesh - src_count_mesh)), 1)

    chi_square = np.sum(src_count_mesh**2 / (total_count_mesh + (total_count_mesh - src_count_mesh)), 1) \
                - 2 * n * np.sum(src_count_mesh * effective_area_table_value / (total_count_mesh + (total_count_mesh - src_count_mesh)), 1) \
                + n**2 * np.sum(effective_area_table_value**2 / (total_count_mesh + (total_count_mesh - src_count_mesh)), 1)

    return n, chi_square


def select_units(src_count_sum_master, src_count_sum_slave):
    """Both units if their source counts agree within 1 sigma, otherwise the brighter one."""
    delta_unit_counts = abs(src_count_sum_master - src_count_sum_slave)
    unit_counts_sigma = np.sqrt(src_count_sum_master + src_count_sum_slave)
    if delta_unit_counts <= unit_counts_sigma:
        return ['master', 'slave'], delta_unit_counts, unit_counts_sigma
    if src_count_sum_master > src_count_sum_slave:
        return ['master'], delta_unit_counts, unit_counts_sigma
    return ['slave'], delta_unit_counts, unit_counts_sigma


def earth_horizon(eci, time_obj):
    """Earth center and the sky blocked by the Earth, as in the research script."""
    ts = load.timescale()
    t = ts.utc(time_obj.year, time_obj.month, time_obj.day, time_obj.hour, time_obj.minute, time_obj.second)
    d = Distance(m=[eci[0]*1000, eci[1]*1000, eci[2]*1000])  # km to m
    p = Geocentric(d.au, t=t)
    g = wgs84.subpoint(p)
    sc_height = g.elevation.m
    # NOTE (to be checked, kept as in the research script): earth_r is the distance from
    # the Earth's center to the satellite, not the Earth's radius, so the blocked sky
    # below comes out larger than arcsin(R_earth / (R_earth + height)).
    earth_r = np.sqrt(
        np.sum([(eci[0]*1000)**2,
                (eci[1]*1000)**2,
                (eci[2]*1000)**2])
        )
    earth_eci = np.array([-eci[0], -eci[1], -eci[2]])
    earth_ra, earth_dec = eci2equatorial(earth_eci[0], earth_eci[1], earth_eci[2])

    # Infer earth obstacle (research script: "not yet check detail, looks correct!!!")
    obstacle_angle = (90 - np.arccos(earth_r / (earth_r + sc_height)) * (180/np.pi)) * (np.pi/180)
    t_angle = np.arange(0, 2*np.pi, np.pi/100)
    horizon_x =  (np.sin(obstacle_angle)*np.cos(-earth_dec/180*np.pi+np.pi*0.5)*np.cos(earth_ra/180*np.pi))*np.cos(t_angle)\
                -(np.sin(obstacle_angle)*np.sin( earth_ra /180*np.pi))*np.sin(t_angle)\
                +(np.cos(obstacle_angle)*np.sin(-earth_dec/180*np.pi+np.pi*0.5)*np.cos(earth_ra/180*np.pi))
    horizon_y =  (np.sin(obstacle_angle)*np.cos(-earth_dec/180*np.pi+np.pi*0.5)*np.sin(earth_ra/180*np.pi))*np.cos(t_angle)\
                -(np.sin(obstacle_angle)*np.cos( earth_ra /180*np.pi))*np.sin(t_angle)\
                +(np.cos(obstacle_angle)*np.sin(-earth_dec/180*np.pi+np.pi*0.5)*np.sin(earth_ra/180*np.pi))
    horizon_z = -(np.sin(obstacle_angle)*np.sin(-earth_dec/180*np.pi+np.pi*0.5))*np.cos(t_angle)\
                + np.cos(obstacle_angle)*np.cos(-earth_dec/180*np.pi+np.pi*0.5)
    horizon_ra = np.array([])
    horizon_dec = np.array([])
    for horizon_idx in range(len(horizon_x)):
        horizon_ra_temp, horizon_dec_temp = eci2equatorial(horizon_x[horizon_idx], horizon_y[horizon_idx], horizon_z[horizon_idx])
        horizon_ra = np.append(horizon_ra, horizon_ra_temp)
        horizon_dec = np.append(horizon_dec, horizon_dec_temp)

    if np.count_nonzero(np.abs(np.diff(horizon_ra))>300)==1:
        horizon_dec = horizon_dec[np.argsort(horizon_ra)]
        horizon_ra  = horizon_ra[np.argsort(horizon_ra)]
        horizon_ra = np.append(horizon_ra,np.ones(50)*359.99)
        horizon_ra = np.append(horizon_ra,np.ones(50)*0.01)
        if earth_dec < 0:
            horizon_dec = np.append(horizon_dec, np.linspace(horizon_dec[-1],-90,num=50))
            horizon_dec = np.append(horizon_dec, np.linspace(-90,horizon_dec[0],num=50))
        else:
            horizon_dec = np.append(horizon_dec, np.linspace(horizon_dec[-1],90,num=50))
            horizon_dec = np.append(horizon_dec, np.linspace(90,horizon_dec[0],num=50))
        horizon_parts = [(horizon_ra, horizon_dec)]
    elif np.count_nonzero(np.abs(np.diff(horizon_ra))>300)==2:
        split_index_1 = np.where(np.abs(np.diff(horizon_ra))>300)[0][0]
        split_index_2 = np.where(np.abs(np.diff(horizon_ra))>300)[0][1]
        horizon_ra_1  = np.roll(horizon_ra,-split_index_1-1)[0:(split_index_2-split_index_1)]
        horizon_ra_2  = np.roll(horizon_ra,-split_index_2-1)[0:len(horizon_ra)-(split_index_2-split_index_1)]
        horizon_dec_1 = np.roll(horizon_dec,-split_index_1-1)[0:(split_index_2-split_index_1)]
        horizon_dec_2 = np.roll(horizon_dec,-split_index_2-1)[0:len(horizon_ra)-(split_index_2-split_index_1)]
        horizon_ra_1  = np.append(horizon_ra_1,np.ones(50)*359.99)
        horizon_ra_2  = np.append(horizon_ra_2,np.ones(50)*0.01)
        horizon_dec_1 = np.append(horizon_dec_1,np.linspace(horizon_dec_1[-1],horizon_dec_1[0],num=50))
        horizon_dec_2 = np.append(horizon_dec_2,np.linspace(horizon_dec_2[-1],horizon_dec_2[0],num=50))
        horizon_parts = [(horizon_ra_1, horizon_dec_1), (horizon_ra_2, horizon_dec_2)]
    else:
        horizon_parts = [(horizon_ra, horizon_dec)]

    return earth_ra, earth_dec, horizon_parts


def sun_position(time_obj):
    sun_coords = get_sun(Time(time_obj, scale='utc'))
    return sun_coords.ra.degree, sun_coords.dec.degree


def milkyway_position():
    longitude = np.linspace(0, 360, 100)  # disk
    latitude = np.zeros(100)  # disk
    milkyway = SkyCoord(longitude, latitude, unit=units.deg, frame='galactic')
    milkyway_equatorial = milkyway.transform_to('icrs')  # ~ equatorial ~ eci
    milkyway_ra, milkyway_dec = milkyway_equatorial.ra.degree, milkyway_equatorial.dec.degree
    milkyway_center_ra = milkyway_ra[0]  # core @ longitude = 0
    milkyway_center_dec = milkyway_dec[0]  # core @ latitude = 0
    milkyway_dec = milkyway_dec[np.argsort(milkyway_ra)]
    milkyway_ra = milkyway_ra[np.argsort(milkyway_ra)]
    return milkyway_ra, milkyway_dec, milkyway_center_ra, milkyway_center_dec


#====================
### input ###
_table_cache = {}


def load_tables(unit):
    """[Medium, Hard, Soft] response tables of a unit as arrays (cached)."""
    tables = []
    for spectrum in SPECTRUM_TYPES:
        path = os.path.join(TABLE_DIR, TABLE_FILE.format(spectrum=spectrum, unit=unit))
        if path not in _table_cache:
            if not os.path.exists(path):
                raise LocalizationError(f'Response table not found: {path}')
            _table_cache[path] = np.array(pd.read_csv(path))
        tables.append(_table_cache[path])
    return tables


def band_label(main_energy_band=MAIN_ENERGY_BAND):
    return f'{main_energy_band[0]:g}-{main_energy_band[1]:g}keV'


def read_trigger_output(path):
    """Counts, attitude and timing of the Find Trigger output (first row)."""
    trigger_data = pd.read_csv(path)
    label = band_label()
    src_cols = [f'{det} SRC Count ({label})' for det in DETECTORS]
    bkg_cols = [f'{det} BKG Count ({label})' for det in DETECTORS]
    missing = [c for c in src_cols + bkg_cols if c not in trigger_data.columns]
    if missing:
        used_band = trigger_data['Main Energy Band [keV]'][0] if 'Main Energy Band [keV]' in trigger_data.columns else None
        if used_band is not None:
            raise LocalizationError(
                f'The trigger output uses the main energy band {used_band} keV, but the response tables '
                f'are made for {MAIN_ENERGY_BAND[0]:g}-{MAIN_ENERGY_BAND[1]:g} keV. Run Find Trigger again '
                f'with the default main energy band.')
        raise LocalizationError(f'Not a Find Trigger output: missing column(s) {", ".join(missing[:3])} ...')

    attitude = {}
    for name, gui_col in ATTITUDE_COLUMN_MAP.items():
        col = name if name in trigger_data.columns else gui_col  # research output uses the names directly
        if col not in trigger_data.columns:
            raise LocalizationError(f'The trigger output has no attitude column {gui_col} ({name}).')
        attitude[name] = float(trigger_data[col][0])

    return {
        'src': {det: float(trigger_data[f'{det} SRC Count ({label})'][0]) for det in DETECTORS},
        'bkg': {det: float(trigger_data[f'{det} BKG Count ({label})'][0]) for det in DETECTORS},
        'attitude': attitude,
        'trigger_utc': str(trigger_data['Trigger UTC'][0]) if 'Trigger UTC' in trigger_data.columns else '',
        'T50': trigger_data['T50'][0] if 'T50' in trigger_data.columns else None,
        'T90': trigger_data['T90'][0] if 'T90' in trigger_data.columns else None,
    }


def output_prefix(trigger_output_path):
    """<input>_main50-300keV_trigger_output.csv -> <input>_main50-300keV"""
    base = os.path.basename(trigger_output_path)
    for suffix in ('_trigger_output.csv', '.csv'):
        if base.endswith(suffix):
            return base[:-len(suffix)]
    return base


#====================
### main entry ###
def run_localization(trigger_output_path, out_dir=None, plot_style=DEFAULT_PLOT_STYLE, dpi=DEFAULT_DPI,
                     make_plots=True, log=print, progress=None, is_cancelled=None):
    """
    Localize the GRB of one Find Trigger output.

    Parameters
    ----------
    trigger_output_path : str
        <input>_trigger_output.csv written by Find Trigger.
    out_dir : str or None
        Output folder; None = the folder of the trigger output.
    plot_style : 'light' or 'dark'
    log, progress, is_cancelled : callbacks (message), (step, total, text), () -> bool

    Returns a dict with the unit selection and one entry per localized unit.
    Raises LocalizationError when the input cannot be used.
    """
    if plot_style not in PLOT_STYLES:
        raise ValueError(f'plot_style must be one of {list(PLOT_STYLES)}')
    out_dir = out_dir or os.path.dirname(os.path.abspath(trigger_output_path))
    os.makedirs(out_dir, exist_ok=True)
    prefix = output_prefix(trigger_output_path)

    def out_path(name):
        return os.path.join(out_dir, f'{prefix}_{name}')

    def check_cancel():
        if is_cancelled is not None and is_cancelled():
            raise LocalizationError('Cancelled by user.')

    step = [0]

    def report(text, total):
        step[0] += 1
        log(f'[{step[0]}/{total}] {text}')
        if progress is not None:
            progress(step[0], total, text)

    total = 2
    report('Reading the trigger output', total)
    data = read_trigger_output(trigger_output_path)
    src, bkg, attitude = data['src'], data['bkg'], data['attitude']

    # Determine which unit's data to use
    src_count_sum_master = np.sum([src[det] for det in UNIT_DETECTORS['master']])
    src_count_sum_slave = np.sum([src[det] for det in UNIT_DETECTORS['slave']])
    units_to_run, delta_unit_counts, unit_counts_sigma = select_units(src_count_sum_master, src_count_sum_slave)
    log(f'  Master total ({band_label()}): {src_count_sum_master:.2f}')
    log(f'  Slave total  ({band_label()}): {src_count_sum_slave:.2f}')
    log(f'  Delta: {delta_unit_counts:.2f}, 1-sigma: {unit_counts_sigma:.2f}')
    if len(units_to_run) == 2:
        log('  Difference within 1 sigma -> localize with BOTH master and slave')
    else:
        log(f'  Difference > 1 sigma -> localize with the {units_to_run[0]} unit only')
    log('  ' + ' '.join(f'{v:>10}' for v in DETECTORS))
    log('  ' + ' '.join(f'{src[d]:>10.2f}' for d in DETECTORS) + '  (SRC)')
    log('  ' + ' '.join(f'{bkg[d]:>10.2f}' for d in DETECTORS) + '  (BKG)')

    q_sc = Quaternion(attitude['Qw'], attitude['Qx'], attitude['Qy'], attitude['Qz'])
    if q_sc.norm == 0:
        raise LocalizationError('The attitude quaternion is zero (Q1..Q4 all 0).')
    eci = (attitude['ECIx'], attitude['ECIy'], attitude['ECIz'])
    log(f'  Attitude: Qw..Qz = {attitude["Qw"]:g}, {attitude["Qx"]:g}, {attitude["Qy"]:g}, {attitude["Qz"]:g} '
        f'(norm {q_sc.norm:.6g}); ECI = {eci[0]:g}, {eci[1]:g}, {eci[2]:g}')

    # Time for the Sun (and the Earth's sub-point): the Trigger UTC
    try:
        time_obj = datetime.strptime(data['trigger_utc'], TRIGGER_UTC_FORMAT)
        time_source = 'Trigger UTC'
    except ValueError:
        time_obj = datetime.strptime(FALLBACK_TIME, '%Y_%m_%d_%H_%M_%S.%f')
        time_source = 'fallback date'
        log(f'[WARNING] Trigger UTC "{data["trigger_utc"]}" cannot be read; the Sun is placed '
            f'at the fallback date {time_obj:%Y-%m-%d %H:%M:%S}.')

    report('Loading the response tables', total)
    tables = {unit: load_tables(unit) for unit in units_to_run}
    total += 3 * len(units_to_run) + (1 if make_plots else 0)

    unit_results = []
    for unit in units_to_run:
        check_cancel()
        report(f'{unit}: chi-square fit', total)
        table1, table2, table3 = tables[unit]
        effective_area_table_value1 = table1[:, TABLE_VALUE_COLUMNS[unit]]
        effective_area_table_value2 = table2[:, TABLE_VALUE_COLUMNS[unit]]
        effective_area_table_value3 = table3[:, TABLE_VALUE_COLUMNS[unit]]
        # object arrays, as trigger_data.iloc[0, ...].to_numpy() gives in the research script
        bkg_count = np.array([bkg[det] for det in UNIT_DETECTORS[unit]], dtype=object)
        src_count = np.array([src[det] for det in UNIT_DETECTORS[unit]], dtype=object)
        total_count = bkg_count + src_count

        n1, chi_square1 = calc_chi2(src_count, total_count, effective_area_table_value1)
        n2, chi_square2 = calc_chi2(src_count, total_count, effective_area_table_value2)
        n3, chi_square3 = calc_chi2(src_count, total_count, effective_area_table_value3)

        # Find the best fit
        which_table = np.argmin(np.array([np.min(chi_square1), np.min(chi_square2), np.min(chi_square3)]))
        table, chi_square, n = ((table1, chi_square1, n1), (table2, chi_square2, n2), (table3, chi_square3, n3))[which_table]
        spectrum_type = SPECTRUM_TYPES[which_table]
        chi_min_idx = np.argmin(chi_square)
        location_xyz = table[chi_min_idx, 0:3]
        best_fit_N = n[chi_min_idx]
        location_theta, location_phi = cartesian2spherical(location_xyz[0], location_xyz[1], location_xyz[2])

        check_cancel()
        report(f'{unit}: rotating to RA/Dec', total)
        # Deal with the rotation by quaternion for the location and the table then transform to Ra & Dec
        q_location = Quaternion(0, location_xyz[0], location_xyz[1], location_xyz[2])
        q_location_eci = q_sc * q_location * q_sc.inverse
        location_ra, location_dec = eci2equatorial(q_location_eci[1], q_location_eci[2], q_location_eci[3])

        table_ra_list, table_dec_list = [], []
        for direction_idx in range(len(table)):
            q_table = Quaternion(0, table[direction_idx, 0], table[direction_idx, 1], table[direction_idx, 2])
            q_table_eci = q_sc * q_table * q_sc.inverse
            table_ra_temp, table_dec_temp = eci2equatorial(q_table_eci[1], q_table_eci[2], q_table_eci[3])
            table_ra_list.append(table_ra_temp)
            table_dec_list.append(table_dec_temp)
        table_ra = np.array(table_ra_list, dtype=float)
        table_dec = np.array(table_dec_list, dtype=float)
        chi_square = np.array(chi_square, dtype=float)

        log(f'  {unit}: best fit RA = {location_ra:.3f} deg, Dec = {location_dec:.3f} deg; '
            f'spectrum {spectrum_type} (table {which_table + 1}), N = {best_fit_N:.4g}, '
            f'theta/phi (TASA) = {location_theta:.3f}/{location_phi:.3f} deg, chi2_min = {np.min(chi_square):.3f}')

        fitted_GRB_info = pd.DataFrame({
            'fit_ra'            : location_ra,
            'fit_dec'           : location_dec,
            'fit_spectrum_type' : spectrum_type,
            'fit_N'             : best_fit_N,
            'fit_theta'         : location_theta,
            'fit_phi'           : location_phi,
            'fit_table'         : which_table + 1,
        }, index=[0])
        fitted_path = out_path(f'{unit}_fitted_GRB_info.csv')
        fitted_GRB_info.to_csv(fitted_path, index=False)
        log(f'  Saved {fitted_path}')

        check_cancel()
        report(f'{unit}: 3-sigma region', total)
        result = {
            'unit': unit, 'fit_ra': float(location_ra), 'fit_dec': float(location_dec),
            'fit_spectrum_type': spectrum_type, 'fit_N': float(best_fit_N),
            'fit_theta': float(location_theta), 'fit_phi': float(location_phi),
            'fit_table': int(which_table + 1), 'chi2_min': float(np.min(chi_square)),
            'fitted_info_path': fitted_path, 'points_path': None, 'n_points_3sigma': 0,
            'plot_paths': {},  # plot style -> {'all_sky': path, 'zoom': path}
            # kept so the sky maps can be drawn again in another style without refitting
            'plot_data': {'table_ra': table_ra, 'table_dec': table_dec, 'chi_square': chi_square,
                          'location_ra': float(location_ra), 'location_dec': float(location_dec)},
        }
        points = _points_inside_3sigma(table_ra, table_dec, chi_square)
        if points is not None:
            result['points_path'] = out_path(f'{unit}_points_inside_3sigma.csv')
            result['n_points_3sigma'] = len(points)
            points.to_csv(result['points_path'], index=False)
            log(f'  Outermost level {np.min(chi_square) + DELTA_CHI2_LEVELS[-1]:.2f}: {len(points)} points '
                f'saved to {result["points_path"]}')
        else:
            log('  [WARNING] No 3-sigma contour; no points saved.')
        unit_results.append(result)

    localization = {
        'trigger_output_path': trigger_output_path,
        'out_dir': out_dir,
        'units': units_to_run,
        'src_count_sum_master': float(src_count_sum_master),
        'src_count_sum_slave': float(src_count_sum_slave),
        'delta_unit_counts': float(delta_unit_counts),
        'unit_counts_sigma': float(unit_counts_sigma),
        'trigger_utc': data['trigger_utc'],
        'sun_time': f'{time_obj:%Y-%m-%d %H:%M:%S} ({time_source})',
        'T50': data['T50'], 'T90': data['T90'],
        'plot_style': plot_style,
        'unit_results': unit_results,
        # for draw_sky_maps()
        'plot_context': {'eci': eci, 'time_obj': time_obj, 'prefix': prefix, 'out_dir': out_dir, 'dpi': dpi},
    }
    if make_plots:
        check_cancel()
        report(f'Drawing the {plot_style} sky maps', total)
        draw_sky_maps(localization, plot_style, log=log)
    log('Localization done.')
    return localization


def draw_sky_maps(localization, plot_style, log=print):
    """
    Draw the all-sky and zoom-in sky maps of every localized unit in plot_style,
    from the fit kept in the result of run_localization() (no refitting).
    Files: <prefix>_<unit>_sky_map_<style>.png and <prefix>_<unit>_sky_map_zoom_<style>.png.
    Sets and returns unit_result['plot_paths'][plot_style] for each unit.
    """
    if plot_style not in PLOT_STYLES:
        raise ValueError(f'plot_style must be one of {list(PLOT_STYLES)}')
    ctx = localization['plot_context']

    def out_path(name):
        return os.path.join(ctx['out_dir'], f'{ctx["prefix"]}_{name}')

    paths = {}
    for unit_result in localization['unit_results']:
        unit, d = unit_result['unit'], unit_result['plot_data']
        log(f'  {unit}: drawing the {plot_style} sky maps')
        unit_result['plot_paths'][plot_style] = _plot_sky_maps(
            d['table_ra'], d['table_dec'], d['chi_square'], d['location_ra'], d['location_dec'],
            ctx['eci'], ctx['time_obj'], plot_style, ctx['dpi'],
            out_path(f'{unit}_sky_map_{plot_style}.png'), out_path(f'{unit}_sky_map_zoom_{plot_style}.png'), log)
        paths[unit] = unit_result['plot_paths'][plot_style]
    return paths


#====================
### plots ###
def _mollweide_x(ra_deg):
    return ra_deg * (np.pi/180) - np.pi


def _points_inside_3sigma(table_ra, table_dec, chi_square):
    """3-sigma points without drawing the sky map."""
    fig, ax = plt.subplots(1, 1, subplot_kw={'projection': 'mollweide'})
    contour_3sigma = ax.tricontour(_mollweide_x(table_ra), table_dec * (np.pi/180), chi_square,
                                   levels=[np.min(chi_square) + DELTA_CHI2_LEVELS[-1]], linewidths=0, colors='none')
    points = points_inside_outer_contour(contour_3sigma, table_ra, table_dec, chi_square)
    plt.close(fig)
    return points


def _plot_sky_maps(table_ra, table_dec, chi_square, location_ra, location_dec, eci, time_obj,
                   plot_style, dpi, all_sky_path, zoom_path, log):
    style, fg = PLOT_STYLES[plot_style]
    plot_paths = {}
    with plt.style.context(style):
        # Plot figure
        fig1, ax1 = plt.subplots(1, 1, figsize=(10, 5), subplot_kw={'projection': 'mollweide'})

        # Define some plot info
        chi_min = np.min(chi_square)
        chi_max = np.min(chi_square) + DELTA_CHI2_LEVELS[-1]
        plot_index = chi_square < chi_max

        # Earth (needs the satellite position)
        if np.any(np.array(eci, dtype=float) != 0):
            earth_ra, earth_dec, horizon_parts = earth_horizon(eci, time_obj)
            ax1.scatter(_mollweide_x(earth_ra), earth_dec * (np.pi/180),
                        marker='x', s=100, linewidth=1, color='deepskyblue', label='Center of Earth', zorder=7)
            for part_idx, (horizon_ra, horizon_dec) in enumerate(horizon_parts):
                ax1.plot(_mollweide_x(horizon_ra), horizon_dec * (np.pi/180),
                         linewidth=1, color='skyblue', alpha=0.3, zorder=8)
                ax1.fill(_mollweide_x(horizon_ra), horizon_dec * (np.pi/180),
                         color='skyblue', alpha=0.3, label='Sky Covered by Earth' if part_idx == 0 else None, zorder=8)
        else:
            log('  [WARNING] Satellite position X, Y, Z is all zero; the Earth is not drawn.')

        # Sun
        sun_ra, sun_dec = sun_position(time_obj)
        ax1.scatter(_mollweide_x(sun_ra), sun_dec * (np.pi/180),
                    marker='o', s=100, color='gold', label='Sun', zorder=6)

        # Milky Way
        milkyway_ra, milkyway_dec, milkyway_center_ra, milkyway_center_dec = milkyway_position()
        ax1.plot(_mollweide_x(milkyway_ra), milkyway_dec * (np.pi/180),
                 linewidth=1, color='silver', label='Disk of Milkyway', zorder=5)
        ax1.scatter(_mollweide_x(milkyway_center_ra), milkyway_center_dec * (np.pi/180),
                    marker='o', s=100, color='silver', label='Center of Milkyway', zorder=5)

        # Plot the distribution of location
        scatter = ax1.scatter(_mollweide_x(table_ra[plot_index]), table_dec[plot_index] * (np.pi/180),
                              marker='o', s=10, c=chi_square[plot_index], edgecolors='none',
                              cmap=CHI2_CMAPS[plot_style], vmin=chi_min, vmax=chi_max, zorder=1)

        # Plot color bar
        cbar = fig1.colorbar(scatter,
                             orientation='horizontal', aspect=33, pad=0.03,
                             boundaries=np.linspace(chi_min, chi_max, 100),
                             ticks=[chi_min] + [chi_min + level for level in DELTA_CHI2_LEVELS])
        cbar.ax.tick_params(direction='in', length=10, width=2, color=fg, labelsize=10)
        cbar.set_label('Chi-Squared', fontsize=10, weight='bold')
        cbar.ax.set_position([0.14, 0.10, 0.45, 0.03])  # [left, bottom, width, height]

        levels = [chi_min + level for level in DELTA_CHI2_LEVELS]  # 1, 2, 3 sigma

        # 3-sigma contour paths; the one with the most table points is the main region
        contour_3sigma = ax1.tricontour(_mollweide_x(table_ra), table_dec * (np.pi/180), chi_square,
                                        levels=[levels[-1]], linewidths=0, colors='none')
        paths_3sigma = [Path(p) for p in contour_3sigma.allsegs[0]]
        points = np.column_stack([_mollweide_x(table_ra), table_dec * (np.pi/180)])
        main_path = None
        if paths_3sigma:
            points_count_in_path = [np.sum(p.contains_points(points)) for p in paths_3sigma]
            main_path = paths_3sigma[int(np.argmax(points_count_in_path))]

        # All contours. Each separate piece is drawn as its own line: drawn as one
        # contour set, the Mollweide projection resamples the path with
        # Path.interpolated(), which turns the jump between two pieces into a straight
        # line (false lines across the map; the research script still has them).
        # The contour data are the same, only the drawing differs.
        contour_all = ax1.tricontour(_mollweide_x(table_ra), table_dec * (np.pi/180), chi_square,
                                     levels=levels, linewidths=0, colors='none')
        for level_path in contour_all.get_paths():
            for piece in level_path.to_polygons(closed_only=False):
                ax1.plot(piece[:, 0], piece[:, 1], color=fg, linewidth=1, zorder=2)
        contour_all.remove()

        # Best fit
        ax1.scatter(_mollweide_x(location_ra), location_dec * (np.pi/180),
                    marker='x', s=100, linewidth=2, color='lightcoral', label='Best Fit Location', zorder=4)

        # Adjust ticks label
        xticks = np.array([-150, -120, -90, -60, -30, 0, 30, 60, 90, 120, 150]) * (np.pi/180.0)
        xtick_labels = ['30°', '60°', '90°', '120°', '150°', '180°', '210°', '240°', '270°', '300°', '330°']
        ax1.set_xticks(xticks)
        ax1.set_xticklabels(xtick_labels, fontsize=12)
        yticks = np.array([-75, -60, -45, -30, -15, 0, 15, 30, 45, 60, 75]) * (np.pi/180.0)
        ytick_labels = ['-75°', '-60°', '-45°', '-30°', '-15°', '0°', '15°', '30°', '45°', '60°', '75°']
        ax1.set_yticks(yticks)
        ax1.set_yticklabels(ytick_labels, fontsize=12)

        ax1.grid(linewidth=0.3)
        ax1.set_xlabel('R.A.', fontsize=12, weight='bold')
        ax1.set_ylabel('Dec.', fontsize=12, weight='bold')

        # Legend: best fit first, then the others in drawing order (as in the research script)
        handles, labels = ax1.get_legend_handles_labels()
        order = [labels.index('Best Fit Location')] + [i for i, l in enumerate(labels) if l != 'Best Fit Location']
        fig1.legend([handles[i] for i in order], [labels[i] for i in order], loc='lower right',
                    bbox_to_anchor=(0.85, 0.03), fontsize=8, borderpad=0.5, labelspacing=0.4, handlelength=1.5)
        ax1.set_title('All-Sky Map', fontsize=25, weight='bold', loc='center', pad=20)

        fig1.savefig(all_sky_path, bbox_inches='tight', dpi=dpi)
        plt.close(fig1)
        plot_paths['all_sky'] = all_sky_path
        log(f'  Saved {all_sky_path}')

        # Zoom-in sky map around the main 3-sigma region
        _plot_zoom(table_ra, table_dec, chi_square, levels, location_ra, location_dec, main_path, fg, dpi, zoom_path)
        plot_paths['zoom'] = zoom_path
        log(f'  Saved {zoom_path}')

    return plot_paths


def _plot_zoom(table_ra, table_dec, chi_square, levels, location_ra, location_dec, main_path, fg, dpi, path):
    linestyles = ['solid', 'dashed', 'dotted']
    legend_lines = [Line2D([0], [0], color=fg, linestyle=ls, linewidth=1.5) for ls in linestyles]
    legend_labels = ['1σ', '2σ', '3σ']

    if location_dec > 70 or location_dec < -70:
        # Near a pole: polar view, radius = angular distance from the pole [deg]
        sign = 1 if location_dec > 0 else -1
        fig, ax = plt.subplots(1, 1, figsize=(8, 8), subplot_kw={'projection': 'polar'})
        r = 90 - sign * table_dec
        ax.tricontour(table_ra * (np.pi/180), r, chi_square, levels=levels,
                      colors=fg, linestyles=linestyles, linewidths=1.5)
        ax.scatter(location_ra * (np.pi/180), 90 - sign * location_dec, marker='x', s=100, linewidth=2,
                   color='lightcoral', zorder=3)
        if main_path is not None:
            r_main = 90 - sign * main_path.vertices[:, 1] * (180/np.pi)
            ax.set_rmax(min(90, np.max(r_main) * 1.2 + 1))
        ax.set_title(f'Zoom-in Sky Map (radius = distance from the {"north" if sign > 0 else "south"} pole [deg])',
                     fontsize=12, pad=20)
        ax.set_xlabel('R.A.', fontsize=12, weight='bold')
    else:
        # RA centered on the best fit, so a region across RA = 0/360 stays in one piece
        fig, ax = plt.subplots(1, 1, figsize=(8, 6))
        ra_rel = wrap_ra_to_center(table_ra, location_ra)
        ax.tricontour(ra_rel, table_dec, chi_square, levels=levels,
                      colors=fg, linestyles=linestyles, linewidths=1.5)
        ax.scatter(0, location_dec, marker='x', s=100, linewidth=2, color='lightcoral', zorder=3)
        if main_path is not None:
            main_ra = wrap_ra_to_center((main_path.vertices[:, 0] + np.pi) * (180/np.pi), location_ra)
            main_dec = main_path.vertices[:, 1] * (180/np.pi)
            margin_ra = 0.1 * (np.max(main_ra) - np.min(main_ra)) + 1
            margin_dec = 0.1 * (np.max(main_dec) - np.min(main_dec)) + 1
            ax.set_xlim(np.min(main_ra) - margin_ra, np.max(main_ra) + margin_ra)  # RA increases to the right, as in the all-sky map
            ax.set_ylim(np.min(main_dec) - margin_dec, np.max(main_dec) + margin_dec)
        ticks = ax.get_xticks()
        ax.set_xticks(ticks)
        ax.set_xticklabels([f'{(t + location_ra) % 360:.4g}°' for t in ticks])
        ax.set_xlabel('R.A.', fontsize=12, weight='bold')
        ax.set_ylabel('Dec.', fontsize=12, weight='bold')
        ax.set_title('Zoom-in Sky Map', fontsize=16, weight='bold')

    legend_lines.append(Line2D([0], [0], marker='x', color='lightcoral', linestyle='none', markersize=10, markeredgewidth=2))
    legend_labels.append(f'Best Fit (RA {location_ra:.2f}°, Dec {location_dec:.2f}°)')
    ax.legend(legend_lines, legend_labels, loc='upper right', fontsize=9)
    ax.grid(linewidth=0.3)
    fig.savefig(path, bbox_inches='tight', dpi=dpi)
    plt.close(fig)

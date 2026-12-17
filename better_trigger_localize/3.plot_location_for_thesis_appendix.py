#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# Version: 2026/10/5

### package ###
import numpy as np
import pandas as pd 
from datetime import datetime
import matplotlib.pyplot as plt
from matplotlib.colors import ListedColormap
plt.style.use('default')
from matplotlib.path import Path

from pyquaternion import Quaternion

from skyfield.positionlib import Geocentric
from skyfield.api import load, Distance, wgs84

from astropy import units
from astropy.time import Time
from astropy.coordinates import get_sun, SkyCoord

import localization_functions as lf

#====================
# Energy bins setting
#energy_bins = np.linspace(50, 500, 10)
energy_bins = np.array([50, 100, 150, 200, 250, 350, 500])
n_energy_bins = len(energy_bins) - 1  # = 6

# Detector features
n_unit = 4  # M1-M4 or S1-S4
n_features = n_unit * n_energy_bins

detectors = ['NN', 'NP', 'NT', 'NB', 'PN', 'PP', 'PT', 'PB']


### ground truth variable ###

# Select whether the input is self-defined or from effective area table
is_self_defined_simulated_GRB = True    # False: from effective area table

# Select the test spectrum type
#test_table_number = 1 # medium energy
#test_table_number = 2 # hard energy
test_table_number = 3 # soft energy

if test_table_number ==1:
    test_spectrum_type = 'medium'
elif test_table_number ==2:
    test_spectrum_type = 'hard'
elif test_table_number ==3:
    test_spectrum_type = 'soft'

if is_self_defined_simulated_GRB:
    # Define GRB property parameters
    table_number = None
    test_spectrum_type = 'self-defined'

# GRB properties
test_fluence = 4e-6 # erg/cm^2

grb_theta = 135 # deg, in mass-model coordinate
grb_phi   = 120 # deg, in mass-model coordinate

# GT attributes
GT_alpha = '-0p5'
GT_E_peak = 100

# Suffix of trigger output
suffix_for_output = '6bins_for_thesis_appendix_v2'

# Naming the all-sky map
suffix_for_AllSkyMap = '6bins_for_thesis_appendix_B.2_1013'

# The Path of the Effective Area Table
## Testing -> Using the original tables for now
#effectiveArea_table_master_medium = np.array(pd.read_csv('./0.table/linear_big_typical1_response.csv'))
#effectiveArea_table_master_hard   = np.array(pd.read_csv('./0.table/linear_big_typical2_response.csv'))
#effectiveArea_table_master_soft   = np.array(pd.read_csv('./0.table/linear_big_typical3_response.csv'))
#effectiveArea_table_slave_medium  = np.array(pd.read_csv('./0.table/linear_big_typical1_response.csv'))
#effectiveArea_table_slave_hard    = np.array(pd.read_csv('./0.table/linear_big_typical2_response.csv'))
#effectiveArea_table_slave_soft    = np.array(pd.read_csv('./0.table/linear_big_typical3_response.csv'))

effectiveArea_table_master_medium = np.array(pd.read_csv('./0.table/Big_table_GTM_ver4_Soft_master.csv'))
effectiveArea_table_master_hard   = np.array(pd.read_csv('./0.table/Big_table_GTM_ver4_Hard_master.csv'))
effectiveArea_table_master_soft   = np.array(pd.read_csv('./0.table/Big_table_GTM_ver4_Medium_master.csv'))
effectiveArea_table_slave_medium  = np.array(pd.read_csv('./0.table/Big_table_GTM_ver4_Soft_slave.csv'))
effectiveArea_table_slave_hard    = np.array(pd.read_csv('./0.table/Big_table_GTM_ver4_Hard_slave.csv'))
effectiveArea_table_slave_soft    = np.array(pd.read_csv('./0.table/Big_table_GTM_ver4_Medium_slave.csv'))

# HSL from 270deg, 100% & 50% to 270deg, 100% & 100%
cmap = np.zeros([256, 4])
cmap[:, 0] = np.linspace(128/256, 255/256, 256) # R start to end
cmap[:, 1] = np.linspace(0/256  , 255/256, 256) # G start to end
cmap[:, 2] = np.linspace(255/256, 255/256, 256) # B start to end
cmap[:, 3] = np.flip(np.linspace(0.9, 0.9, 256)) # A start to end
cmap = ListedColormap(cmap)
#====================

### main ###

# Load trigger output to extract bkg and src counts
trigger_data = pd.read_csv(f'./2.trigger/trigger_output_{test_fluence}_{grb_theta}_{grb_phi}_{test_spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}_{suffix_for_output}.csv')
#trigger_data = pd.read_csv('./2.trigger/trigger_output_4e-05_135_120_self-defined_6bins.csv')

# Determine which unit's data to use
src_count_sum_master = np.sum(np.array(trigger_data)[0, 4+n_unit: 4+n_unit*2])
src_count_sum_slave = np.sum(np.array(trigger_data)[0, 4: 4+n_unit])

delta_unit_counts = abs(src_count_sum_master - src_count_sum_slave)
unit_counts_sigma = np.sqrt(src_count_sum_master + src_count_sum_slave)

print("Master total (50-300keV):", src_count_sum_master)
print("Slave total (50-300keV):", src_count_sum_slave)
print("Delta       :", delta_unit_counts)
print("1-sigma     :", unit_counts_sigma)
print("====================")

if delta_unit_counts <= unit_counts_sigma:
    print("Difference within 1σ → Run BOTH master and slave localization")
    units_to_run = ["master", "slave"]
else:
    if src_count_sum_master > src_count_sum_slave:
        units_to_run = ["master"]
        print("Difference > 1σ → Run only master unit localization")
    else:
        units_to_run = ["slave"]
        print("Difference > 1σ → Run only slave unit localization")

# Sum the counts in energy bins for checking
energy_bins_summed_SRC_count_data = pd.DataFrame({
    det: [trigger_data.iloc[:, 4 + i*n_energy_bins : 4 + i*n_energy_bins + n_energy_bins].sum().sum()]
    for i, det in enumerate(detectors)
})
energy_bins_summed_BKG_count_data = pd.DataFrame({
    det: [trigger_data.iloc[:, 4 + 8*n_energy_bins + i*n_energy_bins : 4 + 8*n_energy_bins + i*n_energy_bins + n_energy_bins].sum().sum()]
    for i, det in enumerate(detectors)
})
energy_bins_summed_count_data = pd.concat(
    [energy_bins_summed_SRC_count_data, energy_bins_summed_BKG_count_data],
    ignore_index=True
)   # Row 0: SRC count, Row 1: BKG count
print(f"Check energy_bins_summed_count_data:\n{energy_bins_summed_count_data}")

# Check the counts in 50-300 keV range
print("Checking counts in 50-300 keV range:")
rows = [
    detectors,
    trigger_data.iloc[0, 4 : 4 + n_unit * 2].to_numpy(),
    trigger_data.iloc[0, 4 + n_unit * 2 : 4 + n_unit * 4].to_numpy(),
]
for row in rows:
    print(" ".join(f"{str(v):>10}" for v in row))

# Assign unit info
for unit in units_to_run:

    if unit == "master":
        table1 = effectiveArea_table_master_medium
        table2 = effectiveArea_table_master_hard
        table3 = effectiveArea_table_master_soft
        effective_area_table_value1 = table1[:, 7: 7+4]
        effective_area_table_value2 = table2[:, 7: 7+4]
        effective_area_table_value3 = table3[:, 7: 7+4]
        bkg_count = trigger_data.iloc[0, 4 + n_unit*3 : 4 + n_unit*4].to_numpy()
        src_count = trigger_data.iloc[0, 4 + n_unit : 4 + n_unit*2].to_numpy()

    elif unit == "slave":
        table1 = effectiveArea_table_slave_medium
        table2 = effectiveArea_table_slave_hard
        table3 = effectiveArea_table_slave_soft
        effective_area_table_value1 = table1[:, 3: 3+4]
        effective_area_table_value2 = table2[:, 3: 3+4]
        effective_area_table_value3 = table3[:, 3: 3+4]
        bkg_count = trigger_data.iloc[0, 4 + n_unit*2 : 4 + n_unit*3].to_numpy()
        src_count = trigger_data.iloc[0, 4 : 4 + n_unit].to_numpy()

    print("====================")
    print("Using", unit, "unit for localization.")

    total_count = bkg_count + src_count

    # Mesh data to fit
    #src_count_mesh, _ = np.meshgrid(src_count, np.arange(0, len(table1)))
    #total_count_mesh, _ = np.meshgrid(total_count, np.arange(0, len(table1)))

    ## Calculate Chi-squared, (S - N*T)^2 / O
    #n1 = np.sum(src_count_mesh * effective_area_table_value1 / total_count_mesh, 1) / \
    #     np.sum(effective_area_table_value1**2 / total_count_mesh, 1)
    #chi_square1 = np.sum(src_count_mesh**2 / total_count_mesh, 1) \
    #              - 2 * n1 * np.sum(src_count_mesh * effective_area_table_value1 / total_count_mesh, 1) \
    #              + n1**2 * np.sum(effective_area_table_value1**2 / total_count_mesh, 1)
    #n2 = np.sum(src_count_mesh * effective_area_table_value2 / total_count_mesh, 1) / \
    #     np.sum(effective_area_table_value2**2 / total_count_mesh, 1)
    #chi_square2 = np.sum(src_count_mesh**2 / total_count_mesh, 1) \
    #              - 2 * n2 * np.sum(src_count_mesh * effective_area_table_value2 / total_count_mesh, 1) \
    #              + n2**2 * np.sum(effective_area_table_value2**2 / total_count_mesh, 1)
    #n3 = np.sum(src_count_mesh * effective_area_table_value3 / total_count_mesh, 1) / \
    #     np.sum(effective_area_table_value3**2 / total_count_mesh, 1)
    #chi_square3 = np.sum(src_count_mesh**2 / total_count_mesh, 1) \
    #              - 2 * n3 * np.sum(src_count_mesh * effective_area_table_value3 / total_count_mesh, 1) \
    #              + n3**2 * np.sum(effective_area_table_value3**2 / total_count_mesh, 1)
    def calc_chi2(src_count, total_count, effective_area_table_value):
        src_count_mesh, _ = np.meshgrid(src_count, np.arange(len(effective_area_table_value)))
        total_count_mesh, _ = np.meshgrid(total_count, np.arange(len(effective_area_table_value)))
    
        n = np.sum(src_count_mesh * effective_area_table_value / (total_count_mesh + (total_count_mesh - src_count_mesh)), 1) / \
            np.sum(effective_area_table_value**2 / (total_count_mesh + (total_count_mesh - src_count_mesh)), 1)
    
        chi_square = np.sum(src_count_mesh**2 / (total_count_mesh + (total_count_mesh - src_count_mesh)), 1) \
                    - 2 * n * np.sum(src_count_mesh * effective_area_table_value / (total_count_mesh + (total_count_mesh - src_count_mesh)), 1) \
                    + n**2 * np.sum(effective_area_table_value**2 / (total_count_mesh + (total_count_mesh - src_count_mesh)), 1)
    
        return n, chi_square

    n1, chi_square1 = calc_chi2(src_count, total_count, effective_area_table_value1)
    n2, chi_square2 = calc_chi2(src_count, total_count, effective_area_table_value2)
    n3, chi_square3 = calc_chi2(src_count, total_count, effective_area_table_value3)

    # Find the best fit
    which_table = np.argmin(np.array([np.min(chi_square1), np.min(chi_square2), np.min(chi_square3)]))
    #which_table = 2 # For testing
    if which_table == 0:      # Medium
        table         = table1
        spectrum_type = 'Medium'
        chi_min_idx   = np.argmin(chi_square1)
        chi_square    = chi_square1
        location_xyz  = table1[chi_min_idx, 0:3]
        best_fit_N    = n1[chi_min_idx]
    elif which_table == 1:    # Hard
        table         = table2
        spectrum_type = 'Hard'
        chi_min_idx   = np.argmin(chi_square2)
        chi_square    = chi_square2
        location_xyz  = table2[chi_min_idx, 0:3]
        best_fit_N    = n2[chi_min_idx]
    elif which_table == 2:    # Soft
        table         = table3
        spectrum_type = 'Soft'
        chi_min_idx   = np.argmin(chi_square3)
        chi_square    = chi_square3
        location_xyz  = table3[chi_min_idx, 0:3]
        best_fit_N    = n3[chi_min_idx]
    location_theta, location_phi  = lf.cartesian2spherical(location_xyz[0], location_xyz[1], location_xyz[2])

    # Load real GRB info. to compare best fit
    real_grb_info = pd.read_csv(f'./1.input/real_grb_info_{test_fluence}_{grb_theta}_{grb_phi}_{test_spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}.csv')
    real_grb_table = real_grb_info['Table Number'][0]
    if real_grb_table == 1:
        real_spectrum_type = 'Medium'
    elif real_grb_table == 2:
        real_spectrum_type = 'Hard'
    elif real_grb_table == 3:
        real_spectrum_type = 'Soft'
    else:
        real_spectrum_type = 'self-defined'
    real_grb_theta = real_grb_info['GRB Theta (TASA)'][0]
    real_grb_phi = real_grb_info['GRB Phi (TASA)'][0]
    real_grb_x, real_grb_y, real_grb_z  = lf.spherical2cartesian(real_grb_theta, real_grb_phi)

    print('real_table:', real_grb_table)
    print('real_spectrum_type:', real_spectrum_type)
    print('real_theta (TASA):', real_grb_theta)
    print('real_phi (TASA):', real_grb_phi)
    print('fit_table:', which_table+1)
    print('fit_spectrum_type:', spectrum_type)
    print('fit_theta (TASA):', location_theta)
    print('fit_phi (TASA):', location_phi)
    print('====================')

    # Deal with the rotation by quaternion for GRB and the table then transform to Ra & Dec
    q_sc = Quaternion(trigger_data['Qw'][0], trigger_data['Qx'][0], trigger_data['Qy'][0], trigger_data['Qz'][0])
    q_real_grb = Quaternion(0, real_grb_x, real_grb_y, real_grb_z)
    q_location = Quaternion(0, location_xyz[0], location_xyz[1], location_xyz[2])
    q_real_grb_eci = q_sc * q_real_grb * q_sc.inverse
    q_location_eci = q_sc * q_location * q_sc.inverse
    real_grb_ra, real_grb_dec = lf.eci2equatorial(q_real_grb_eci[1], q_real_grb_eci[2], q_real_grb_eci[3])
    location_ra, location_dec = lf.eci2equatorial(q_location_eci[1], q_location_eci[2], q_location_eci[3])
    print('real_ra:', real_grb_ra)
    print('real_dec:', real_grb_dec)
    print('fit_ra:', location_ra)
    print('fit_dec:', location_dec)
    print('====================')

    table_ra = np.array([])
    table_dec = np.array([])
    for direction_idx in range(len(table)):
        q_table = Quaternion(0, table[direction_idx, 0], table[direction_idx, 1], table[direction_idx, 2])
        q_table_eci = q_sc * q_table * q_sc.inverse
        table_ra_temp, table_dec_temp = lf.eci2equatorial(q_table_eci[1], q_table_eci[2], q_table_eci[3])
        table_ra = np.append(table_ra, table_ra_temp)
        table_dec = np.append(table_dec, table_dec_temp)

    # Save the GRB information into CSV
    fitted_GRB_info = {
        'fit_ra'            : location_ra,
        'fit_dec'           : location_dec,
        'fit_spectrum_type' : spectrum_type,
        'fit_N'             : best_fit_N,
        'fit_theta'         : location_theta,
        'fit_phi'           : location_phi,
        'fit_table'         : which_table+1,
        'real_ra'           : real_grb_ra,
        'real_dec'          : real_grb_dec,
        'real_spectrum_type': real_spectrum_type,
        'real_theta'        : real_grb_theta,
        'real_phi'          : real_grb_phi,
        'real_table'        : real_grb_table
    }
    df_fitted_GRB_info = pd.DataFrame(fitted_GRB_info, index=[0])
    df_fitted_GRB_info.to_csv(f'./3.location_table/fitted_GRB_info_{test_fluence}_{grb_theta}_{grb_phi}_{test_spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}_{unit}_{suffix_for_AllSkyMap}.csv', index=False)

    # Debug===========
    print('q_sc:', q_sc, '| norm =', q_sc.norm)
    print('dec vs 90-theta :', location_dec, 90 - location_theta, '| diff =', location_dec - (90 - location_theta))
    print('ra  vs phi%360  :', location_ra, location_phi % 360,'| diff =', location_ra - (location_phi % 360))

    # Select time arbitrary
    time_obj = datetime.strptime('2024_02_07_00_00_00.000000', '%Y_%m_%d_%H_%M_%S.%f')

    # Calculate position of earth (center is fixed, but skyfield package depends on time)
    ts = load.timescale()
    t = ts.utc(time_obj.year, time_obj.month, time_obj.day, time_obj.hour, time_obj.minute, time_obj.second)
    d = Distance(m=[trigger_data['ECIx']*1000, trigger_data['ECIy']*1000, trigger_data['ECIz']*1000]) # km to m
    p = Geocentric(d.au, t=t)
    g = wgs84.subpoint(p)
    sc_height = g.elevation.m
    earth_r = np.sqrt(
        np.sum([(trigger_data['ECIx']*1000)**2,
                (trigger_data['ECIy']*1000)**2,
                (trigger_data['ECIz']*1000)**2])
        )
    earth_eci = np.array([-trigger_data['ECIx'], -trigger_data['ECIy'], -trigger_data['ECIz']])
    earth_ra, earth_dec = lf.eci2equatorial(earth_eci[0], earth_eci[1], earth_eci[2])

    # Infer earth obstacle (not yet check detail, looks correct!!!)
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
        horizon_ra_temp, horizon_dec_temp = lf.eci2equatorial(horizon_x[horizon_idx], horizon_y[horizon_idx], horizon_z[horizon_idx])
        horizon_ra = np.append(horizon_ra, horizon_ra_temp)
        horizon_dec = np.append(horizon_dec, horizon_dec_temp)

    if np.count_nonzero(np.abs(np.diff(horizon_ra))>300)==1:
        is_horizon_split = False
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
    elif np.count_nonzero(np.abs(np.diff(horizon_ra))>300)==2:
        is_horizon_split = True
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
    else:
        is_horizon_split = False

    # Calculate position of sun (change with time, day is obvious)
    sun_coords = get_sun(Time(time_obj, scale='utc'))
    sun_ra = sun_coords.ra.degree
    sun_dec = sun_coords.dec.degree

    # Calculate position of milkyway's disk and core (fix in equatorial)
    longitude = np.linspace(0, 360, 100) # disk
    latitude = np.zeros(100) # disk
    milkyway = SkyCoord(longitude, latitude, unit=units.deg, frame='galactic')
    milkyway_equatorial = milkyway.transform_to('icrs') # ~ equatorial ~ eci
    milkyway_ra, milkyway_dec = milkyway_equatorial.ra.degree, milkyway_equatorial.dec.degree
    milkyway_center_ra = milkyway_ra[0] # core @ longitude = 0
    milkyway_center_dec = milkyway_dec[0] # core @ latitude = 0
    milkyway_dec = milkyway_dec[np.argsort(milkyway_ra)]
    milkyway_ra = milkyway_ra[np.argsort(milkyway_ra)]

    # Plot figure
    fig1, ax1 = plt.subplots(1, 1, figsize=(10, 5), subplot_kw={'projection': 'mollweide'})

    # Define some plot info
    chi_min = np.min(chi_square)
    chi_max = np.min(chi_square) + 11.8
    plot_index = chi_square < chi_max

    # Plot earth center
    ax1.scatter(earth_ra * (np.pi/180) - np.pi, earth_dec * (np.pi/180), 
                marker='x', s=100, linewidth=1, color='deepskyblue', label='Center of Earth', zorder=7)

    # Plot earth obstacle (not yet check detail, looks correct!!!)
    if is_horizon_split==True:
        print('test')
        ax1.plot(horizon_ra_1 * (np.pi/180) - np.pi, horizon_dec_1 * (np.pi/180), color='skyblue', alpha=0.3, zorder=8)
        ax1.fill(horizon_ra_1 * (np.pi/180) - np.pi, horizon_dec_1 * (np.pi/180), color='skyblue', alpha=0.3, zorder=8)
        ax1.plot(horizon_ra_2 * (np.pi/180) - np.pi, horizon_dec_2 * (np.pi/180), color='skyblue', alpha=0.3, zorder=8)
        ax1.fill(horizon_ra_2 * (np.pi/180) - np.pi, horizon_dec_2 * (np.pi/180), color='skyblue', alpha=0.3, zorder=8)
    else:
        ax1.plot(horizon_ra * (np.pi/180) - np.pi, horizon_dec * (np.pi/180), 
                 linewidth=1, color='skyblue', alpha=0.3, zorder=8)
        ax1.fill(horizon_ra * (np.pi/180) - np.pi, horizon_dec * (np.pi/180), 
                 color='skyblue', alpha=0.3, label='Sky Covered by Earth', zorder=8)

    # Plot sun
    ax1.scatter(sun_ra * (np.pi/180) - np.pi, sun_dec * (np.pi/180), 
                marker='o', s=100, color='gold', label='Sun', zorder=6)

    # Plot milkyway
    ax1.plot(milkyway_ra * (np.pi/180) - np.pi, milkyway_dec * (np.pi/180), 
             linewidth=1, color='silver', label='Disk of Milkyway', zorder=5)
    ax1.scatter(milkyway_center_ra * (np.pi/180) - np.pi, milkyway_center_dec * (np.pi/180), 
                marker='o', s=100, color='silver', label='Center of Milkyway', zorder=5)

    # Plot the distribution of location 
    scatter = ax1.scatter(table_ra[plot_index] * (np.pi/180) - np.pi, table_dec[plot_index] * (np.pi/180), 
                          marker='o', s=10, c=chi_square[plot_index], edgecolors='none',
                          cmap=cmap, vmin=chi_min, vmax=chi_max, zorder=1)

    # Plot color bar
    cbar = fig1.colorbar(scatter, 
                        orientation='horizontal', aspect=33, pad=0.03,
                        boundaries=np.linspace(chi_min, chi_max, 100), 
                        ticks=[chi_min, chi_min+2.3, chi_min+6.18, chi_min+11.8])
    cbar.ax.tick_params(direction='in', length=10, width=2, color='black', labelsize=10)
    cbar.set_label('Chi-Squared', fontsize=10, weight='bold')
    cbar.ax.set_position([0.14, 0.10, 0.45, 0.03])  # [left, bottom, width, height]


    # Test
    levels = [chi_min + 2.3, chi_min + 6.18, chi_min + 11.8]  # 1σ, 2σ, 3σ (Reference: Numerical Recipes)

    # -----------------------------
    # 1. Extract the 3σ contour paths using tricontour and convert them to Path objects
    # -----------------------------
    contour_3sigma = ax1.tricontour(
        table_ra * (np.pi/180) - np.pi,
        table_dec * (np.pi/180),
        np.array(chi_square, dtype='float'),
        levels=[levels[-1]],  # 3σ
        linewidths=0, colors='none'
    )

    paths_3sigma_ndarray = contour_3sigma.allsegs[0]
    paths_3sigma = [Path(p) for p in paths_3sigma_ndarray]  # 轉成 Path

    # -----------------------------
    # 2. Calculate the number of points inside each 3σ contour path and find the one with the maximum points
    # -----------------------------
    points = np.column_stack([
        table_ra * (np.pi/180) - np.pi,
        table_dec * (np.pi/180)
    ])

    points_count_in_path = []
    for p in paths_3sigma:
        mask = p.contains_points(points)
        points_count_in_path.append(np.sum(mask))

    # Find the path with the maximum number of points inside
    main_idx = int(np.argmax(points_count_in_path))
    main_path = paths_3sigma[main_idx]

    # -----------------------------
    # 3. Filter the points within the 3σ region with the maximum number of points
    # -----------------------------
    mask_in_main = main_path.contains_points(points)

    # -----------------------------
    # 4. Plot contour
    # -----------------------------
    # all 3σ contour

    ax1.tricontour(
        table_ra * (np.pi/180) - np.pi,
        table_dec * (np.pi/180),
        np.array(chi_square, dtype='float'),
        levels=levels,
        colors='black', linewidths=1, zorder=2
    )


    # Only plot 1σ、2σ contour
    """
    ax1.tricontour(
        table_ra[mask_in_main] * (np.pi/180) - np.pi,
        table_dec[mask_in_main] * (np.pi/180),
        np.array(chi_square, dtype=float)[mask_in_main],
        levels=levels[:-1],
        colors='black', linewidths=1, zorder=2
    )
    """

    # Save the direction data points inside the 3-sigma contour and the spectrum type of the best fit
    lf.save_points_inside_outer_contour(contour_3sigma, table_ra, table_dec, chi_square, output_filename=f'./3.location_table/equatorial_direction_points_inside_3sigma_{test_fluence}_{grb_theta}_{grb_phi}_{test_spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}_{unit}_{suffix_for_AllSkyMap}.csv')

    # Plot the ground truth and the best fit 
    ax1.scatter(real_grb_ra * (np.pi/180) - np.pi, real_grb_dec * (np.pi/180), 
                marker='x', s=100, linewidth=2, color='limegreen', label='Test Location (Ground Truth)', zorder=3)
    ax1.scatter(location_ra * (np.pi/180) - np.pi, location_dec * (np.pi/180), 
                marker='x', s=100, linewidth=2, color='lightcoral', label='Best Fit Location', zorder=4)

    # Adjust ticks label
    xticks = np.array([-150, -120, -90, -60, -30, 0, 30, 60, 90, 120, 150]) * (np.pi/180.0)
    xtick_labels = ['30°', '60°', '90°', '120°', '150°', '180°', '210°', '240°', '270°', '300°', '330°']
    plt.xticks(xticks, xtick_labels, fontsize=12)
    yticks = np.array([-75, -60, -45, -30, -15, 0, 15, 30, 45, 60, 75]) * (np.pi/180.0)
    ytick_labels = ['-75°', '-60°', '-45°', '-30°', '-15°', '0°', '15°', '30°', '45°', '60°', '75°']
    plt.yticks(yticks, ytick_labels, fontsize=12)

    # Save figure
    ax1.grid(linewidth=0.3)
    ax1.set_xlabel('R.A.', fontsize=12, weight='bold')
    ax1.set_ylabel('Dec.', fontsize=12, weight='bold')

    handles, labels = plt.gca().get_legend_handles_labels()
    legend_order_list = [6, 5, 0, 1, 2, 3, 4]
    fig1.legend([handles[i] for i in legend_order_list], [labels[i] for i in legend_order_list], loc='lower right'
                , bbox_to_anchor=(0.85, 0.03), fontsize=8, borderpad=0.5, labelspacing=0.4, handlelength=1.5)
    plt.title('All-Sky Map', fontsize=25, weight='bold', loc='center', pad=20)

    #fig1.savefig(f'./3.location/sky_map_{test_fluence}_{grb_theta}_{grb_phi}_{test_spectrum_type}.png', bbox_inches='tight', dpi=300)
    #fig1.savefig(f'./Test_for_RL/sky_map_{test_fluence}_{grb_theta}_{grb_phi}_{test_spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}_{unit}_{suffix_for_AllSkyMap}.png', bbox_inches='tight', dpi=400)    # Testing
    fig1.savefig(f'./Test_for_RL/sky_map_{test_fluence}_{grb_theta}_{grb_phi}_{test_spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}_{unit}_{suffix_for_AllSkyMap}.png', bbox_inches='tight', dpi=400)    # Testing
    fig1.savefig(f'./All_sky_map_for_use/sky_map_{test_fluence}_{grb_theta}_{grb_phi}_{test_spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}_{unit}_{suffix_for_AllSkyMap}.pdf', bbox_inches='tight')
    #plt.show()
    #plt.show()
    #plt.show()
    #plt.close(fig1)
    #====================
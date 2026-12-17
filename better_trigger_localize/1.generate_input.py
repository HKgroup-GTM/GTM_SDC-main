#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# Version: 2026/9/22

### package ###
import os
import numpy as np
import pandas as pd
import localization_functions as lf
import matplotlib.pyplot as plt
from datetime import datetime
#====================

### variable ###

# Select np random seed
np.random.seed(234895)

# Select whether the input is self-defined or from effective area table
is_self_defined_simulated_GRB = True    # False: from effective area table

#===== From self-defined parameters and corresponding simulation results =====#
src_duration = 10  # s

BKG_lightcurve = './1.input/RL_GTM_ver4_gen_new_input_BKG_1000s_with_energy_lightcurve.csv'
SRC_lightcurve = './1.input/RL_GTM_ver4_gen_new_input_SRC_10s_4e-05_135_120_alpha-0p5_Ep100_with_energy_lightcurve.csv'

#====== From Effective Area Table ======#
# Select a spectrum type
#table_number = 1 # medium energy
# table_number = 2 # hard energy
table_number = 3 # soft energy

if table_number ==1:
    spectrum_type = 'medium'
elif table_number ==2:
    spectrum_type = 'hard'
elif table_number ==3:
    spectrum_type = 'soft'
    
# grb_random_direction = True
grb_random_direction = False

# Light curve properties
bkg_count_rate = 42.6 # #/s from 2021.06.09_CountRate_v3.pdf
lc_bin_size = 0.01 # s

#====================
# GRB properties
test_fluence = 4e-5 # erg/cm^2

grb_type = 'LGRB'
# grb_type = 'SGRB'

grb_theta = 135 # deg, in mass-model coordinate
grb_phi   = 120 # deg, in mass-model coordinate

total_duration = 1000 # s

# GT attributes
GT_alpha = '-0p5'
GT_E_peak = 100
#====================

### function ###
def spherical2cartesian(input_theta, input_phi): # [deg]
    output_x = np.sin(input_theta * (np.pi/180)) * np.cos(input_phi * (np.pi/180))
    output_y = np.sin(input_theta * (np.pi/180)) * np.sin(input_phi * (np.pi/180))
    output_z = np.cos(input_theta * (np.pi/180))
    return np.array([output_x, output_y, output_z])

def cartesian2spherical(input_x, input_y, input_z):
    output_theta = np.arctan2(np.sqrt(input_x**2 + input_y**2), input_z) * (180/np.pi) # always work
    output_phi   = np.arctan2(input_y, input_x) * (180/np.pi)
    return np.array([output_theta, output_phi]) # [deg]

def generate_data_poisson(data_type, ideal_data, start_time, time_interval, sensor, storage):
    if data_type == 'BKG' or data_type == 'LGRB':
        real_data = np.random.poisson(ideal_data, time_interval) # fluctuate by Poisson distribution
        for each_real_data, time in zip(real_data, range(start_time, start_time+time_interval, 1)):
            sensor_id   = np.ones(each_real_data) * (sensor+1)
            real_time   = np.random.uniform(time, time+1, each_real_data) # randomly give time tag
            sensor_time = (np.vstack((sensor_id, real_time))).T # np.vstack (n,) + (n,) = (2, n)
            storage     = np.concatenate((storage, sensor_time), axis=0) # concatenate along row (axis 0)
    elif data_type == 'SGRB':
        real_data   = np.random.poisson(ideal_data * time_interval) # rescale 1 to 0.5 s
        sensor_id   = np.ones(real_data) * (sensor+1)
        real_time   = np.random.uniform(start_time, start_time+time_interval, real_data)
        sensor_time = (np.vstack((sensor_id, real_time))).T
        storage     = np.concatenate((storage, sensor_time), axis=0)
    else:
        print('please select data_type!')
    return storage

def merge_lightcurves(bkg_csv, src_csv, grb_start):
    """
    Merge source light curve into background light curve at a specified start time.

    Parameters:
    - bg_csv: str, path to background CSV file ["Time", "Detector"]
    - src_csv: str, path to source CSV file ["Time", "Detector"]
    - grb_start: float, start time (s) to insert the source light curve

    Returns:
    - merged_df: pandas DataFrame with columns ["Time", "Detector"], sorted by Time
    """
    # Load CSV
    bkg_df = pd.read_csv(bkg_csv)
    src_df = pd.read_csv(src_csv)

    # Shift source time by grb_start
    src_df_shifted = src_df.copy()
    src_df_shifted['Time'] = src_df_shifted['Time'] + grb_start

    # Merge background and shifted source data
    merged_df = pd.concat([bkg_df, src_df_shifted], ignore_index=True)

    # Sort by time
    merged_df.sort_values(by='Time', inplace=True)
    merged_df.reset_index(drop=True, inplace=True)

    return merged_df

def plot_lightcurve_to_png(merged_df, output_figure):
    """
    Generate a 0.001-second binned light curve from self-defined data and save it as a figure.

    Parameters
    ----------
    merged_df : pandas.DataFrame
        DataFrame containing event data with at least a "Time" column.
        Each row represents one detected photon (i.e., one count).

    output_figure : str
        Output filename for the figure (e.g., "lightcurve.png").
    """
    # Font
    plt.rcParams["font.family"] = "Times New Roman"

    # Ensure that the required Time column exists
    if "Time" not in merged_df.columns:
        raise ValueError("merged_df must contain a 'Time' column")

    # Define 0.001-second time bins covering the full time range
    bin_width = 0.01
    t_min = np.floor(merged_df["Time"].min())
    t_max = np.ceil(merged_df["Time"].max())
    n_bins = int(round((t_max - t_min) / bin_width))
    bins = t_min + np.arange(n_bins + 1) * bin_width

    # Histogram the photon arrival times
    # Since each row corresponds to one photon event,
    # the histogram counts represent photon counts per bin
    counts, edges = np.histogram(merged_df["Time"], bins=bins)

    # Compute bin centers for plotting
    bin_centers = edges[:-1] + bin_width / 2

    # Convert counts per bin to count rate (counts / s)
    rate = counts / bin_width  

    # Create the light curve plot
    plt.figure()

    plt.step(bin_centers, counts, where='mid', color='black', linewidth=0.3)    # Change from counts to rate if count rate is desired
    plt.xlabel("Time (s)")
    plt.ylabel(f"Counts / ({bin_width:g} s)")
    #plt.title("Light Curve of the Simulated GRB")
    plt.tight_layout()

    # Save the figure as a figure
    plt.savefig(output_figure, dpi=400)
    plt.close()

#====================

### main ###

if is_self_defined_simulated_GRB:
    # Define GRB property parameters
    table_number = None
    spectrum_type = 'self-defined'
    grb_duration = src_duration  # s
    grb_theta_TASA, grb_phi_TASA = lf.Cosima2TASA_or_TASA2Cosima_spherical(grb_theta, grb_phi) # deg, in TASA satellite coordinate

    # Choose GRB starting time randomly
    grb_start = np.random.randint(total_duration - src_duration) # s
    print(f"GRB start time: {grb_start} (s)")

    # Merge light curves
    lightcurve = merge_lightcurves(BKG_lightcurve, SRC_lightcurve, grb_start)

    # Save the merged light curve as a figure
    plot_lightcurve_to_png(lightcurve, f"./1.input/self_defined_lightcurve_{lc_bin_size}sbin_{test_fluence}_{grb_theta}_{grb_phi}_alpha{GT_alpha}_Ep{GT_E_peak}.png")


else: 
    # Load big table
    #table = np.array(pd.read_csv(f'./0.table/linear_big_typical{table_number}_response.csv'))
    table = np.array(pd.read_csv(f'./0.table/Big_table_GTM_ver4_Soft_of_combined_EAT_converted.csv'))

    # Choose GRB starting time randomly
    grb_start = np.random.randint(total_duration - 10) # s

    # GRB properties based on table and GRB type
    if table_number == 1:
        if grb_type == 'SGRB':
            grb_duration = 0.5       # s
            ref_fluence  = 2e-5      # erg/cm^2
        elif grb_type == 'LGRB':
            grb_duration = 10        # s
            ref_fluence  = 4e-4      # erg/cm^2
        else:
            print('please select GRB type!')
    elif table_number == 2:
        if grb_type == 'SGRB':
            grb_duration = 0.5       # s
            ref_fluence  = 4.0507e-5 # erg/cm^2
        elif grb_type == 'LGRB':
            grb_duration = 10        # s
            ref_fluence  = 8.1014e-4 # erg/cm^2
        else:
            print('please select GRB type!')
    elif table_number == 3:
        if grb_type == 'SGRB':
            grb_duration = 0.5       # s
            ref_fluence  = 8.9764e-6 # erg/cm^2
        elif grb_type == 'LGRB':
            grb_duration = 10        # s
            ref_fluence  = 1.7952e-4 # erg/cm^2
        else:
            print('please select GRB type!')
    else:
        print('please select filename!')

    # Choose GRB direction
    if grb_random_direction:
        grb_direction_idx = np.random.randint(len(table))
    else:
        x, y, z = spherical2cartesian(grb_theta, grb_phi)
        x *= -1 # transfer GTM's x to TASA's x
        z *= -1 # transfer GTM's z to TASA's z
        table_xyz = table[:, 0:3]
        table_x_diff = table_xyz[:, 0] - x
        table_y_diff = table_xyz[:, 1] - y
        table_z_diff = table_xyz[:, 2] - z
        table_distance = np.array([])
        for direction_idx in range(len(table_xyz)):
            distance = (table_x_diff[direction_idx]**2 +\
                        table_y_diff[direction_idx]**2 +\
                        table_z_diff[direction_idx]**2)**0.5
            table_distance = np.append(table_distance, distance)
        grb_direction_idx = np.argmin(table_distance)
    grb_xyz = table[grb_direction_idx, 0:3]
    grb_theta_TASA, grb_phi_TASA = cartesian2spherical(grb_xyz[0], grb_xyz[1], grb_xyz[2]) # deg, in satellite coordinate

    # Decide bkg count rate, slightly change with time
    bkg_count_rate_list = bkg_count_rate * (0.95 + 0.05 * np.square(np.arange(0, 1, 1/total_duration)))

    # Decide src count rate
    # (flux * A scale) * responce(area) = count rate
    test_effective_area = table[grb_direction_idx, 3:11]
    src_count_rate_list = (245.96 * (test_fluence/ref_fluence)) * test_effective_area

    # Create empty array to store data
    sensor_data = np.empty(shape=[0, 2])
    for sensor in range(8):     # sensor ID: 1-8
        sensor_data = generate_data_poisson('BKG', bkg_count_rate_list, 
                                            0, total_duration, 
                                            sensor, sensor_data)
        sensor_data = generate_data_poisson(grb_type, src_count_rate_list[sensor], 
                                            grb_start, grb_duration, 
                                            sensor, sensor_data)
    sensor_data = sensor_data[np.argsort(sensor_data[:, 1])] # arrange by time

    # Save light curve
    lightcurve             = pd.DataFrame(data=sensor_data, columns=['Detector', 'Time'])
    lightcurve['Detector'] = lightcurve['Detector'].astype(int)
    lightcurve = lightcurve[['Time', 'Detector']]

# Save real GRB info.
real_grb_info = pd.DataFrame({
    'UTC': [datetime.now().strftime('%Y_%m_%d_%H_%M_%S.%f')], 'GRB Fluence': [test_fluence],
    'GRB Start': [grb_start], 'GRB End': [grb_start + grb_duration],
    'GRB Theta (GTM)': [grb_theta], 'GRB Phi (GTM)': [grb_phi],
    'GRB Theta (TASA)': [grb_theta_TASA], 'GRB Phi (TASA)': [grb_phi_TASA],
    'Table Number': [table_number],
    })
real_grb_info.to_csv(f'./1.input/real_grb_info_{test_fluence}_{grb_theta}_{grb_phi}_{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}.csv', index=False)

# Save light curve to CSV
lightcurve.to_csv(f'./1.input/lightcurve_{test_fluence}_{grb_theta}_{grb_phi}_{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}.csv', index=False)

# Save satellite attitude 
# Q is set as no rotation for now; position is set as a random fixed point for now
satellite_attitude         = pd.DataFrame()
satellite_attitude['Time'] = np.linspace(0, total_duration, 100+1)
satellite_attitude['Qw']   = np.ones(100+1)
#satellite_attitude['Qx']   = np.ones(100+1) * -np.sqrt(0.5)        # a 180-degree rotation around the x-axis"
satellite_attitude['Qx']   = np.zeros(100+1)
satellite_attitude['Qy']   = np.zeros(100+1)
satellite_attitude['Qz']   = np.zeros(100+1)
satellite_attitude['ECIx'] = np.ones(100+1) * -12.32691165665816
satellite_attitude['ECIy'] = np.ones(100+1) * 4215.534296188868
satellite_attitude['ECIz'] = np.ones(100+1) * 5318.530945682411
satellite_attitude.to_csv(f'./1.input/satellite_attitude_{test_fluence}_{grb_theta}_{grb_phi}_{spectrum_type}_alpha{GT_alpha}_Ep{GT_E_peak}.csv', index=False)
#====================
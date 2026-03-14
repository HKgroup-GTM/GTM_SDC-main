#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Version: 2026/1/20
Author: Jillian Wu
"""

###============ Package ============###
import numpy as np
import pandas as pd
import os
import glob
import subprocess
import logging
import time
import gzip
from dataclasses import dataclass
from scipy.integrate import quad

from datetime import datetime
import matplotlib.pyplot as plt
from matplotlib.colors import ListedColormap
plt.style.use('default')

from pyquaternion import Quaternion

from skyfield.positionlib import Geocentric
from skyfield.api import load, Distance, wgs84

from astropy import units
from astropy.time import Time
from astropy.coordinates import get_sun, SkyCoord

import localization_functions as lf

import faulthandler
faulthandler.enable(file=open("./logs/fault.log", "w"))

###============ Loogging Setting ============###
LOG_DIR = "logs"
os.makedirs(LOG_DIR, exist_ok=True)

logging.basicConfig(
    level=logging.DEBUG,        # Set to DEBUG for detailed tracing. Else use INFO or WARNING for less verbosity.
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(os.path.join(LOG_DIR, "simulation.log"), mode="a"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)



###============ Dataclass ============###
@dataclass
class SimulationConfig:
    geometry_M: str                     # Path to master geometry
    geometry_S: str                     # Path to slave geometry
    spectral_model: str                 # e.g., "CPL"
    source_file_path: str               # Directory for generated .source file
    simfile_path: str                   # Directory for output .sim.gz
    sim_grb_total_time: float = 60.0    # Default total GRB time for simulations
    CPU_cores_for_mcosima: int = 60     # Default CPU cores for mcosima
    E_min: float = 10.0                 # keV
    E_max: float = 1.0e4                # keV
    source_file_template: str = "refined_localization_GRB_template.source"    # File name of the template source file



###============ Global Variables ============###

# Load the fitted data CSV file from the quick result of 3.plot_location.py
fitted_data = pd.read_csv("./fitted_GRB_info_4e-05_45_60.csv")

# Load the trigger data
trigger_data = pd.read_csv("./trigger_output_4e-05_45_60.csv")

# Dictionary to cache chi-squared results for already-evaluated parameter sets
chi2_cache = {}



###============ Functions ============###

# Defining functions
def remove_old_simulation_files(prefix="refined_localization_GRB.p1"):
    """
    Remove all files in the current directory whose names start with the given prefix, 
    so that the code can generate new simulation files without conflicts.
    """
    pattern = f"{prefix}*"
    files = glob.glob(pattern)

    if not files:
        logger.info(f"No matching files found.")
        return

    for f in files:
        if os.path.isfile(f):
            #logger.info(f"Deleting: {f}")
            os.remove(f)

    logger.info("Removal for old sim files have completed.")


def convert_spectral_type_to_params(fitted_data):
    """
    Convert the spectral type (Soft, Medium, Hard) in the fitted data to the alpha and E_peak for params.
    """
    # Spectral parameters
    spec_params = pd.Series(dtype="float64")

    # Load spectral type from fitted data
    fit_table = fitted_data["fit_table"].iloc[0]

    ## Set them based on the spectral model
    # current spectral model: CPL
    if fit_table == 1:      # Medium
        spec_params["alpha"] = -1.0
        spec_params["E_p"]   = 300
    elif fit_table == 2:    # Hard
        spec_params["alpha"] = -0.5
        spec_params["E_p"]   = 500
    elif fit_table == 3:    # Soft
        spec_params["alpha"] = -1.5
        spec_params["E_p"]   = 100
    
    return spec_params


def define_params(spec_params, fitted_data, trigger_data, spectral_model):
    """
    Define full parameter set from spectral parameters and fitted data.
    -> params (5-dimensional): (theta, phi, alpha, E_p, A)

    Note:
    - "A" represents the spectral normalization coefficient.
    - The theta and phi in params have converted to Cosima coordinates.

    """
    def calculate_normalization_coefficient_A(fit_N, spectral_model, T_90, E_min=10, E_max=1e4):
        """
        Solve for normalization constant A in:
        N_fitted = ∫ A * f_CPL(E) * T90 dE
        """
        alpha = spec_params["alpha"]
        E_p   = spec_params["E_p"]

        # Integrate f_CPL over energy range [E_min, E_max]
        if spectral_model == "CPL":
            f_model = lambda E: lf.SpectrumModel_CPL(E, alpha, E_p)
        else:
            raise ValueError(f"Unknown spectral model: {spectral_model}")
        
        integral, _ = quad(f_model, E_min, E_max)
        if integral == 0:
            raise ValueError("Spectrum integral is zero — cannot compute normalization A")

        # Solve for A
        A = fit_N / (T_90 * integral)

        return A

    # Define params
    params = pd.Series(dtype="float64")
    params["theta"], params["phi"] = lf.Cosima2TASA_or_TASA2Cosima_spherical(fitted_data["fit_theta"].iloc[0], fitted_data["fit_phi"].iloc[0])  # TASA Coordinate -> Cosima Coordinate
    params["alpha"] = spec_params["alpha"]
    params["E_p"]   = spec_params["E_p"]
    params["A"]     = calculate_normalization_coefficient_A(
                        fit_N=fitted_data["fit_N"].iloc[0],
                        spectral_model=spectral_model,
                        T_90=trigger_data["T90"].iloc[0]
                        )

    return params


def apply_physical_constraints(params, init_params):
    """
    Apply physical constraints to the spectral parameters in params.
    """
    constrained_params = params.copy()

    # alpha: initial alpha ± 0.3
    constrained_params["alpha"] = np.clip(
        params["alpha"],
        init_params["alpha"] - 0.3,
        init_params["alpha"] + 0.3
    )
    logger.info(f"Physical constraint for alpha: {init_params['alpha']:.6f} ± 0.3")
    logger.info(f"Constrained alpha: {constrained_params['alpha']:.6f}")

    # E_p: initial E_p ± 150
    constrained_params["E_p"] = np.clip(
        params["E_p"],
        init_params["E_p"] - 150,
        init_params["E_p"] + 150
    )
    logger.info(f"Physical constraint for E_p: {init_params['E_p']:.6f} ± 150")
    logger.info(f"Constrained E_p: {constrained_params['E_p']:.6f}")

    # A: initial A × [1/10, 10]
    constrained_params["A"] = np.clip(
        params["A"],
        init_params["A"] / 10,
        init_params["A"] * 10
    )
    logger.info(f"Physical constraint for A: {init_params['A']:.6e} × [1/10, 10]")
    logger.info(f"Constrained A: {constrained_params['A']:.6e}")

    return constrained_params


def write_spectrum_file(params, spectral_model):
    """
    Generate a GRB spectrum (.dat) file for Cosima and return its file path.
    """
    # Get spectral parameters
    alpha = params["alpha"]
    E_p   = params["E_p"]

    # Define input energy range
    E_lower = 10.0          # keV
    E_upper = 1.0e4         # keV

    with open("refined_localization_GRB.dat", "w") as file:
        for E in np.arange(E_lower, E_upper + 1):
            if spectral_model == "CPL":
                spec_shape = lf.SpectrumModel_CPL(E, alpha, E_p)
            else:
                raise ValueError(f"Unsupported spectral model: {spectral_model}")
            print(f"DP {E:.0f} {spec_shape}", file=file)
    
    spectrum_file = "./refined_localization_GRB.dat"

    return spectrum_file


def write_source_file(template, params, trigger_data, spectrum_file, config: SimulationConfig, output_file="refined_localization_GRB.source"):
    """
    Generate a GRB source file for Cosima based on a 5-dimensional (theta, phi, alpha, E_peak) parameter vector and other input data.
    Each parameter is written according to the expected input format of Cosima.
    Parameters: {geometry}, {grb_time}, {theta}, {phi}, {spectrum_file}, {flux}
    
    Fill the template source file with given parameters and write to output file.
    The template file itself will not be modified.

    Return: 
    1. the path to the generated source file
    2. the used unit in geometry
    """
    # Process parameters
    processed = {}

    ## Determine using geometry_M or geometry_S based on GRB direction
    if 0 <= params["phi"] < np.pi:
        processed["geometry"]   = config.geometry_M
        geometry_unit = "master"
    else:
        processed["geometry"]   = config.geometry_S
        geometry_unit = "slave"

    ## GRB time setting
    #grb_time = trigger_data["T90"].iloc[0] / config.CPU_cores_for_mcosima
    grb_time = config.sim_grb_total_time / config.CPU_cores_for_mcosima
    if grb_time < 1:
        grb_time = 1      # Minimum GRB time set to 1s in case the lines of .sim files are less than 100, which will cause mcosima failing to proceed.
    processed["grb_time"] = grb_time

    ## Other parameters
    processed["theta"]      = params["theta"]
    processed["phi"]        = params["phi"]
    processed["spectrum_file"] = spectrum_file
    
    ## Calculate the flux based on spectral parameters
    def integrand(E):
        if config.spectral_model == "CPL":
            return params["A"] * lf.SpectrumModel_CPL(E, params["alpha"], params["E_p"])
        else:
            raise ValueError(f"Unsupported spectral model: {config.spectral_model}")
    
    flux, flux_err = quad(integrand, config.E_min, config.E_max)
    processed["flux"] = flux

    logger.info(f"Flux computed: {flux:.3e} (#/cm^2/s, model={config.spectral_model})")

    # Fill the source file template
    filled = template.format(**processed)

    # Write to output file
    os.makedirs(config.source_file_path, exist_ok=True)
    output_file = os.path.join(config.source_file_path, output_file)    # Save the source file in the specified directory

    with open(output_file, "w") as file:
        file.write(filled)
    
    logger.info(f"Source file written: {output_file} (geometry={geometry_unit})")
    
    return output_file, geometry_unit


def wait_for_sim_file_ts_ready(sim_gz_name, wait_time=0.2, max_retry=10000):
    """
    Wait until a .sim.gz file has finished writing by checking if the last line starts with "TS".

    Notice: max_retry should be set according to the expected simulation time.
    """
    last_size = -1
    for _ in range(max_retry):
        if not os.path.exists(sim_gz_name):
            time.sleep(wait_time)
            continue

        try:
            current_size = os.path.getsize(sim_gz_name)
            if current_size == last_size:
                # size didn't change, check last line
                with gzip.open(sim_gz_name, 'rt') as f:
                    lines = f.readlines()
                    if lines and lines[-1].startswith("TS"):
                        return True
            last_size = current_size
        except Exception:
            # If the file is being written, read errors may occur
            pass
        time.sleep(wait_time)
    return False


def run_simulation(params, config: SimulationConfig, sim_filename):
    """
    Run Cosima simulation for the given parameter set and return the chi-squared value.

    Warning: mcosima requires the total lines of a single .sim file larger than 100.
    """
    # Search for chi-squared in cache
    ## Round each element to 3 decimals (scalar rounded directly, arrays rounded element-wise)
    key = tuple([float(np.round(v, 3)) for v in params.to_list()])
    #values = params.to_list()
    #key = tuple([np.round(v, 3) if np.isscalar(v) else tuple(np.round(v, 3)) for v in values])
    #key = tuple([v if np.isscalar(v) else tuple(v) for v in params.to_list()])

    if key in chi2_cache:
        logger.info(f"Chi2 cached for params={key}")
        return chi2_cache[key]
    else:
        logger.info(f"Run for parameters: {params.to_dict()}")
    
    # Generate source file
    spectrum_file = write_spectrum_file(params, config.spectral_model)

    source_file_template = os.path.join(config.source_file_path, config.source_file_template) 
    if not os.path.exists(source_file_template):
        raise FileNotFoundError(f"Template file '{source_file_template}' is not found.")

    with open(source_file_template) as f:
        template = f.read()

    source_file, geometry_unit = write_source_file(template, params, trigger_data, spectrum_file, config)

    # Run Cosima simulation
    cosima_cmd = f"mcosima {source_file} -t {config.CPU_cores_for_mcosima}"
    
    log_file = os.path.join(LOG_DIR, f"mcosima_{geometry_unit}.log")        # Log file for mcosima output
    logger.info(f"Running Cosima... Command: {cosima_cmd}")

    with open(log_file, "w") as lfout:
        result = subprocess.run(cosima_cmd, shell=True, stdout=lfout, stderr=subprocess.STDOUT)     # Run Cosima in shell

    if result.returncode != 0:
        logger.error(f"Cosima failed! Check log: {log_file}")
        raise RuntimeError(f"Cosima failed with return code {result.returncode}")
    else:
        logger.info(f"Cosima launched successfully. Log saved: {log_file}")

    # Read Cosima output .sim file
    sim_file = os.path.join(config.simfile_path, sim_filename)
    if not os.path.exists(sim_file):
        logger.error(f".sim.gz not found: {sim_file}")
        raise FileNotFoundError(sim_file)
    
    # List all sub .sim.gz files inside sim_file
    sub_sim_files = []
    with gzip.open(sim_file, 'rt') as f:
        for line in f:
            if line.startswith("IN"):
                _, sim_name = line.strip().split()
                sub_sim_files.append(sim_name + ".gz")
            elif line.startswith("EN"):
                break

    # Wait for each subfile to be fully generated (last line TS appears)
    for sub_file in sub_sim_files:
        full_path = os.path.join(config.simfile_path, sub_file)
        #logger.info(f"Waiting for {full_path} to be fully generated...")
        success = wait_for_sim_file_ts_ready(full_path)
        if not success:
            logger.error(f"Sub .sim.gz file did not finish properly: {full_path}")
            raise RuntimeError(f"Sub .sim.gz file did not finish properly: {full_path}")
        #else:
            #logger.info(f"{full_path} is fully generated.")

    # Process the .sim file to get detector counts and delete it after use
    result = lf.old_process_simfile_for_detector_count(sim_file)
    logger.debug(f"Result of (theta, phi) and the detector counts: {result}")

    detector_counts = np.array(result)
    #detector_counts = np.array(lf.process_simfile_for_detector_count(sim_file))    # 2D array (1, 10): [theta, phi, detector counts for 8 detectors]
    
    ## Delete .sim.gz file
    for sim_file in glob.glob("*.sim.gz"):
        os.remove(sim_file)
        #logger.debug(f"Removed temporary: {sim_file}")

    ## Delete .killcosimas.bash file
    for bash_file in glob.glob("*.killcosimas.bash"):
        os.remove(bash_file)
        #logger.debug(f"Removed temporary: {bash_file}")
    
    # Calculate chi-squared-> (Src - Est)^2 / (Src + Bkg)
    ## Convert the column order of trigger data to fit the est_count order (PN-> MS)
    src_count_mapping = {
        "PP SRC Count": "M1 SRC Count",
        "PT SRC Count": "M2 SRC Count",
        "PB SRC Count": "M3 SRC Count",
        "PN SRC Count": "M4 SRC Count",
        "NN SRC Count": "S1 SRC Count",
        "NT SRC Count": "S2 SRC Count",
        "NB SRC Count": "S3 SRC Count",
        "NP SRC Count": "S4 SRC Count"
    } 
    src_count_order = [
        "M1 SRC Count", "M2 SRC Count", "M3 SRC Count", "M4 SRC Count",
        "S1 SRC Count", "S2 SRC Count", "S3 SRC Count", "S4 SRC Count"
    ]
    bkg_count_mapping = {
        "PP BKG Count": "M1 BKG Count",
        "PT BKG Count": "M2 BKG Count",
        "PB BKG Count": "M3 BKG Count",
        "PN BKG Count": "M4 BKG Count",
        "NN BKG Count": "S1 BKG Count",
        "NT BKG Count": "S2 BKG Count",
        "NB BKG Count": "S3 BKG Count",
        "NP BKG Count": "S4 BKG Count"
    } 
    bkg_count_order = [
        "M1 BKG Count", "M2 BKG Count", "M3 BKG Count", "M4 BKG Count",
        "S1 BKG Count", "S2 BKG Count", "S3 BKG Count", "S4 BKG Count"
    ]

    trigger_data_MS = lf.convert_DFcolumn_PN_to_MS(trigger_data, rename_dict=src_count_mapping, final_order=src_count_order)        # trigger_data[0, 4: 4+8]
    trigger_data_MS = lf.convert_DFcolumn_PN_to_MS(trigger_data, rename_dict=bkg_count_mapping, final_order=bkg_count_order)        # trigger_data[0, 12: 12+8]

    ## Determine which unit to use
    if geometry_unit == "master":
        est_count = detector_counts[0, 2:2+4]       # M1-M4
        src_count = np.array(trigger_data_MS)[0, 4: 4+4]
        bkg_count = np.array(trigger_data_MS)[0, 12: 12+4]
    
    if geometry_unit == "slave":
        est_count = detector_counts[0, 2+4:2+4+4]     # S1-S4
        src_count = np.array(trigger_data_MS)[0, 8: 8+4]
        bkg_count = np.array(trigger_data_MS)[0, 16: 16+4]

    # Avoid division by zero
    eps_safe = 1e-8
    total_count = bkg_count + src_count
    total_count = np.where(total_count <= 0, eps_safe, total_count)

    # Calculate N and chi-squared
    N = np.sum(src_count * est_count / total_count) / \
        np.sum(est_count**2 / total_count)

    chi2 = np.sum(src_count**2 / total_count) \
              - 2 * N * np.sum(src_count * est_count / total_count) \
              + N**2 * np.sum(est_count**2 / total_count)

    chi2_cache[key] = chi2
    logger.info(f"Chi2 computed: {chi2:.3f} (geometry={geometry_unit})")

    return chi2


def numerical_gradient(func, params, eps_dict, *args, **kwargs):
    """
    Compute the numerical gradient based on specified epsilons.
    """
    logger.debug(f"Computing numerical gradient for params: {params.to_dict()}")

    gradient = np.zeros(len(params))
    f0 = func(params, *args, **kwargs)
    logger.debug(f"Function value at original params: {f0:.10f}")

    for i, key in enumerate(params.index):
        params_step = params.copy()
        eps = eps_dict.get(key, 1e-4)   # Default eps=1e-4 if not specified
        params_step[key] += eps

        f1 = func(params_step, *args, **kwargs)
        logger.debug(f"chi^2 at params with {key}={params_step[key]} incremented by eps={eps}: {f1:.10f}")

        gradient[i] = (f1 - f0) / eps
        logger.debug(f"Gradient for {key}: {gradient[i]:.10f}")

    return pd.Series(gradient, index=params.index)


def add_quick_localization_info_to_IterHistory(iteration_output_file, fitted_data, Q_satellite_coord, spec_params, init_params, chi_init):
    
    df = pd.read_csv(iteration_output_file)

    real_theta_Cosima, real_phi_Cosima = lf.Cosima2TASA_or_TASA2Cosima_spherical(fitted_data["real_theta"].iloc[0], fitted_data["real_phi"].iloc[0])
    real_grb_ra, real_grb_dec = lf.spherical2equatorial(fitted_data["real_theta"].iloc[0], fitted_data["real_phi"].iloc[0], Q_satellite_coord)

    metadata = {
        "Iteration": "Init",
        "theta_Cosima": real_theta_Cosima,
        "phi_Cosima": real_phi_Cosima,
        "R.A.": real_grb_ra,
        "Dec.": real_grb_dec,
        "alpha": spec_params["alpha"],
        "E_p": spec_params["E_p"],
        "A": init_params["A"],
        "chi2": chi_init,
        "chi_diff": "None"
    }

    meta_row = pd.DataFrame([metadata])

    # Insert metadata row at the top
    df_out = pd.concat([meta_row, df], ignore_index=True)

    # Save back to CSV
    df_out.to_csv(iteration_output_file, index=False)

    logger.info("Metadata row of the quick localization results inserted at the top of iteration history CSV.")


###============ Variables ============###
spectral_model = "CPL"
geometry_master = "/disk2/jillian/GTM_massmodel_ver4_master_R90/GTM.geo.setup"
geometry_slave = "/disk2/jillian/GTM_massmodel_ver4_slave_R90/GTM.geo.setup"
#spectrum_file = "/disk2/jillian/GTM_simulation/refined_localization/spectrum/longGRB_spectrum_soft.dat"

source_file_path = "./source_file"
simfile_path = os.getcwd()
sim_filename = "refined_localization_GRB.p1.sim.gz"

detector_names = ["M1", "M2", "M3", "M4", "S1", "S2", "S3", "S4"]

config = SimulationConfig(
    geometry_M=geometry_master,
    geometry_S=geometry_slave, 
    spectral_model=spectral_model,
    source_file_path=source_file_path,
    simfile_path=simfile_path,
    sim_grb_total_time=50.0,
    CPU_cores_for_mcosima=50
)


# For Gradient Descent Iteration  <- Manually adjust these values for better performance!
eps_dict = {                # small perturbation "epsilon" for numerical gradient calculation
    "theta": 1e-2,
    "phi":   1e-2,
    "alpha": 1e-3,
    "E_p":   1e-1,
    "A":     1e-2
}
lr_dict = {                 # learning rate=> Decide the step size in each iteration
    "theta": 1e-4,  # last time adjustment: 1e-3
    "phi":   1e-4,  # last time adjustment: 1e-3
    "alpha": 1e-6,  # last time adjustment: 1e-5
    "E_p":   1e-1,  # last time adjustment: 1e-2
    "A":     1e-3
}
termination_diff = 0.001      # termination criteria-> 0.1%
max_iter = 5                 # maximum number of iterations


# For Ground Truth Testing
test_fluence = 4e-5 # erg/cm^2
grb_theta = 45 # deg, in mass-model coordinate
grb_phi   = 60 # deg, in mass-model coordinate
real_spectrum_table = {1: "Medium", 2: "Hard", 3: "Soft"}
real_spectrum = real_spectrum_table.get(fitted_data["real_table"].iloc[0])


# For iteration output
iteration_output_file = "RL_iteration_optimization_history.csv"
history_columns = ["Iteration", "theta_Cosima", "phi_Cosima", "R.A.", "Dec.", "alpha", "E_p", "A", "chi2", "chi_diff"]


# TASA Satellite Quaternion
Q_satellite_coord = Quaternion(trigger_data['Qw'][0], trigger_data['Qx'][0], trigger_data['Qy'][0], trigger_data['Qz'][0])

# Plot all-sky map
all_sky_map_suffix = "RL_GTMMMver4_1224.png"



###========================== Main ==========================###
# Remove old simulation files
remove_old_simulation_files(prefix="refined_localization_GRB.p1")

# Prepare for the 1st parameter set
spec_params = convert_spectral_type_to_params(fitted_data)
init_params = define_params(spec_params, fitted_data, trigger_data, spectral_model)

# Compute the chi2 for initial parameters
params = init_params.copy()
logger.info(f"Initial parameters: {params.to_dict()}")

chi_old = run_simulation(params, config, sim_filename=sim_filename)
chi_init = chi_old
logger.info(f"Chi^2 for the initial parameters: {chi_init:.3f}")

# If the optimization history file exists, remove it
if os.path.exists(iteration_output_file):
    os.remove(iteration_output_file)

# Iteration
last_step_gradient = pd.Series(index=params.index, dtype=float)     # To compare the gradients for logging
for iteration in range(max_iter):
    
    # Gradient descent
    gradient = numerical_gradient(run_simulation, params, eps_dict, config, sim_filename=sim_filename)
    for i, key in enumerate(params.index):
        lr = lr_dict.get(key, 1e-3)     # Default learning rate=1e-3 if not specified
        params[key] -= lr * gradient[key]
        logger.debug(f"Updated {key}: {params[i]:.6f} (learning rate={lr}, gradient={gradient[i]:.6f})")
        logger.debug(f"Last step info for {key}: gradient={last_step_gradient[i]:.6f}")

        last_step_gradient[key] = gradient[key]
    
    # Apply physical constraints
    params = apply_physical_constraints(params, init_params)

    # Compute new chi-squared
    chi_new = run_simulation(params, config, sim_filename=sim_filename)

    # Compute the change in chi-squared
    if chi_old == 0:
        chi_diff = abs(chi_new - chi_old) / abs(chi_old + 1e-8)    # Avoid division by zero
    else:
        chi_diff = abs(chi_new - chi_old) / abs(chi_old)

    logger.info(f"Iter {iteration}: Cosima (theta, phi)= ({params['theta']:.4f}, {params['phi']:.4f}), chi^2={chi_new:.3f}, rel_diff={chi_diff:.4f}, alpha={params['alpha']:.4f}, E_p={params['E_p']:.4f}, A={params['A']:.4e}")

    # Write iteration history to CSV
    location_theta_TASA, location_phi_TASA = lf.Cosima2TASA_or_TASA2Cosima_spherical(params["theta"], params["phi"])

    history_row = pd.DataFrame([{
        "Iteration": iteration,
        "theta_Cosima": params["theta"],
        "phi_Cosima": params["phi"], 
        "R.A.": lf.spherical2equatorial(location_theta_TASA, location_phi_TASA, Q_satellite_coord)[0],
        "Dec.": lf.spherical2equatorial(location_theta_TASA, location_phi_TASA, Q_satellite_coord)[1],
        "alpha": params["alpha"],
        "E_p": params["E_p"],
        "A": params["A"],
        "chi2": chi_new,
        "chi_diff": chi_diff
    }])

    history_row.to_csv(iteration_output_file, mode="a", index=False, header=(iteration == 0))

    # Check termination criteria
    if chi_diff < termination_diff:
        logger.info("Termination criteria met.")

        best_fit_params = params.copy()

        add_quick_localization_info_to_IterHistory(iteration_output_file, fitted_data, Q_satellite_coord, spec_params, init_params, chi_init)
        logger.info(f"Optimization history saved to {iteration_output_file}")
        break

    chi_old = chi_new
else:
    logger.info("Maximum iterations reached without convergence.")

    best_fit_params = params.copy()

    add_quick_localization_info_to_IterHistory(iteration_output_file, fitted_data, Q_satellite_coord, spec_params, init_params, chi_init)
    logger.info(f"Optimization history saved to {iteration_output_file}")

# Get final location in different coordinate systems
location_theta_cosima, location_phi_cosima = best_fit_params['theta'], best_fit_params['phi']
location_theta_TASA, location_phi_TASA = lf.Cosima2TASA_or_TASA2Cosima_spherical(location_theta_cosima, location_phi_cosima)

## Get ground truth location in Cartesian coordinates
real_grb_theta_TASA = fitted_data["real_theta"].iloc[0]
real_grb_phi_TASA   = fitted_data["real_phi"].iloc[0]

# Transform (theta, phi) to (R.A., Dec.)
location_ra, location_dec = lf.spherical2equatorial(location_theta_TASA, location_phi_TASA, Q_satellite_coord)
real_grb_ra, real_grb_dec = lf.spherical2equatorial(real_grb_theta_TASA, real_grb_phi_TASA, Q_satellite_coord)

# Print final results
print("###============= Final Results ============###")
print("Ground Truth Location:", "R.A.: ", real_grb_ra, ",", "Dec.: ", real_grb_dec)
print("Ground Truth Spectrum Type:", real_spectrum)
print("From the quick localization results:", "R.A.: ", fitted_data["fit_ra"].iloc[0], ",", "Dec.: ", fitted_data["fit_dec"].iloc[0])
print("=> Refined Localization Results:", "R.A.: ", location_ra, ",", "Dec.: ", location_dec, ",", "alpha: ", best_fit_params["alpha"], ",", "E_p: ", best_fit_params["E_p"], ",", "A: ", best_fit_params["A"])


#------------ Plot the All-sky Map for Visualization ------------#
# HSL from 270deg, 100% & 50% to 270deg, 100% & 100%
cmap = np.zeros([256, 4])
cmap[:, 0] = np.linspace(128/256, 255/256, 256) # R start to end
cmap[:, 1] = np.linspace(0/256  , 255/256, 256) # G start to end
cmap[:, 2] = np.linspace(255/256, 255/256, 256) # B start to end
cmap[:, 3] = np.flip(np.linspace(0.9, 0.9, 256)) # A start to end
cmap = ListedColormap(cmap)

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
    horizon_ra_temp, horizon_dec_temp = lf.eci2equatorial(horizon_x[horizon_idx],
                                                       horizon_y[horizon_idx],
                                                       horizon_z[horizon_idx])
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

# Plot earth center
ax1.scatter(earth_ra * (np.pi/180) - np.pi, earth_dec * (np.pi/180), 
            marker='x', s=100, linewidth=1, color='deepskyblue', label='Center of Earth', zorder=7)     # legend order=0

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
             color='skyblue', alpha=0.3, label='Sky Covered by Earth', zorder=8)            # legend order=1

# Plot sun
ax1.scatter(sun_ra * (np.pi/180) - np.pi, sun_dec * (np.pi/180), 
            marker='o', s=100, color='gold', label='Sun', zorder=6)                         # legend order=2

# Plot milkyway
ax1.plot(milkyway_ra * (np.pi/180) - np.pi, milkyway_dec * (np.pi/180), 
         linewidth=1, color='silver', label='Disk of Milkyway', zorder=5)                   # legend order=3
ax1.scatter(milkyway_center_ra * (np.pi/180) - np.pi, milkyway_center_dec * (np.pi/180), 
            marker='o', s=100, color='silver', label='Center of Milkyway', zorder=5)        # legend order=4

# Plot distribution of location 
"""
scatter = ax1.scatter(table_ra[plot_index] * (np.pi/180) - np.pi, table_dec[plot_index] * (np.pi/180), 
                      marker='o', s=10, c=chi_square[plot_index], edgecolors='none',
                      cmap=cmap, vmin=chi_min, vmax=chi_max, zorder=1)

cbar = fig1.colorbar(scatter, 
                    orientation='horizontal', aspect=33, pad=0.03,
                    boundaries=np.linspace(chi_min, chi_max, 100), 
                    ticks=[chi_min, chi_min+2.3, chi_min+4.6, chi_min+9.6])
cbar.ax.tick_params(direction='in', length=10, width=2, color='black', labelsize=10)
cbar.set_label('Chi-Squared', fontsize=10, weight='bold')
cbar.ax.set_position([0.14, 0.10, 0.45, 0.03])  # [left, bottom, width, height]
"""

ax1.scatter(real_grb_ra * (np.pi/180) - np.pi, real_grb_dec * (np.pi/180), 
            marker='x', s=70, linewidth=2, color='limegreen', label='Test Location (Ground Truth)', zorder=3)       # legend order=5
ax1.scatter(location_ra * (np.pi/180) - np.pi, location_dec * (np.pi/180), 
            marker='x', s=70, linewidth=2, color='lightcoral', label='Best Fit of Quick Localization', zorder=4)    # legend order=6
ax1.scatter(location_ra * (np.pi/180) - np.pi, location_dec * (np.pi/180), 
            marker='x', s=100, linewidth=2, color='red', label='Best Fit of Refined Localization', zorder=4)        # legend order=7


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
legend_order_list = [7, 6, 5, 0, 1, 2, 3, 4]
fig1.legend([handles[i] for i in legend_order_list], [labels[i] for i in legend_order_list], loc='lower right'
            , bbox_to_anchor=(0.85, 0.03), fontsize=8, borderpad=0.5, labelspacing=0.4, handlelength=1.5)
plt.title('All Sky Map', fontsize=25, weight='bold', loc='center', pad=20)

# Save figure
all_sky_map_filepath = f'./all_sky_map/all_sky_map_{test_fluence}_{grb_theta}_{grb_phi}_{all_sky_map_suffix}'
os.makedirs("./all_sky_map/", exist_ok=True)

fig1.savefig(all_sky_map_filepath, bbox_inches='tight', dpi=300)
print(f'All-sky map saved: {all_sky_map_filepath}')
#plt.show(fig1)
#plt.close(fig1)
#====================================
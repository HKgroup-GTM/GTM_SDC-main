#!/usr/bin/env python3
# -*- coding: utf-8 -*-

###======== Package ========###
import numpy as np
import pandas as pd
from scipy.integrate import quad
import subprocess
import os

import localization_functions as lf


###======== Global Variables ========###

# Load the fitted data CSV file from the quick result of 3.plot_location.py
fitted_data = pd.read_csv("./better_trigger_localize/fitted_GRB_info_4e-05_45_60.csv")

# Load the trigger data
trigger_data = pd.read_csv("./better_trigger_localize/2.trigger/trigger_output_4e-05_45_60.csv")

# Spectral parameters
spec_params = pd.Series(dtype="float64")

# Dictionary to cache chi-squared results for already-evaluated parameter sets
chi2_cache = {}



###======== Functions ========###

# Defining functions
def convert_spectral_type_to_params(spec_params, fitted_data):
    """
    Convert the spectral type (Soft, Medium, Hard) in the fitted data to the alpha and E_peak for params.
    """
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


def define_params(spec_params, fitted_data, trigger_data, spectral_model):
    """
    Define full parameter set from spectral parameters and fitted data.
    -> params (5-dimensional): (theta, phi, alpha, E_p, A)

    Note: "A" represents the spectral normalization coefficient.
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

        # Solve for A
        A = fit_N / (T_90 * integral)
        return A

    # Define params
    params = pd.Series(dtype="float64")
    params["theta"] = fitted_data["fit_theta"]
    params["phi"]   = fitted_data["fit_phi"]
    params["alpha"] = spec_params["alpha"]
    params["E_p"]   = spec_params["E_p"]
    params["A"]     = calculate_normalization_coefficient_A(
                        fit_N=fitted_data["fit_N"],
                        spectral_model=spectral_model,
                        T_90=trigger_data["T90"]
                        )

    return params


def write_spectrum_file(params, spectral_model):
    """
    Generate a GRB spectrum (.dat) file for Cosima.
    """
    # Get spectral parameters
    alpha = params["alpha"]
    E_p   = params["E_p"]

    # Define input energy range
    E_lower = 10          # keV
    E_upper = 10**4       # keV

    with open("refined_localization_GRB.dat", "w") as file:
        for E in np.arange(E_lower, E_upper + 1):
            if spectral_model == "CPL":
                spec_shape = lf.SpectrumModel_CPL(E, alpha, E_p)
            else:
                raise ValueError(f"Unsupported spectral model: {spectral_model}")
            print(f"DP {E:.0f} {spec_shape}", file=file)



def write_source_file(params, filename="refined_localization_GRB_template.source"):
    """
    Generate a GRB source file for Cosima based on a 5-dimensional (theta, phi, alpha, E_peak) parameter vector.
    Each parameter is written according to the expected input format of Cosima.
    """

    geometry = "/disk2/jillian/GTM_massmodel_ver4/GTM.geo.setup"
    spectrum = "/disk2/jillian/GTM_simulation/refined_localization/spectrum/longGRB_spectrum_soft.dat"
    



###======== Variables ========###
spectral_model = "CPL"



###======== Main ========###

# Prepare for the 1st parameter set
convert_spectral_type_to_params(spec_params, fitted_data)
params = define_params(spec_params, fitted_data, trigger_data, spectral_model)


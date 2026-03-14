import pandas as pd
from matplotlib.path import Path
import numpy as np
import os
import gzip


#----- Coordinate transformation functions -----#
def spherical2cartesian(input_theta, input_phi): # [deg]
    output_x = np.sin(input_theta * (np.pi/180)) * np.cos(input_phi * (np.pi/180))
    output_y = np.sin(input_theta * (np.pi/180)) * np.sin(input_phi * (np.pi/180))
    output_z = np.cos(input_theta * (np.pi/180))
    return np.array([output_x, output_y, output_z])


def cartesian2spherical(input_x, input_y, input_z):
    output_theta = np.arctan2(np.sqrt(input_x**2 + input_y**2), input_z) * (180/np.pi) # always work
    output_phi   = np.arctan2(input_y, input_x) * (180/np.pi)
    return np.array([output_theta, output_phi]) # [deg]


def eci2equatorial(input_x, input_y, input_z):
    output_ra  = np.mod(np.arctan2(input_y, input_x) * (180/np.pi), 360) # phi in 0 to 360
    output_dec = np.arctan2(input_z, np.sqrt(input_x**2 + input_y**2)) * (180/np.pi) # theta in -90 to 90
    return output_ra, output_dec # [deg]

def Cosima2TASA_or_TASA2Cosima_spherical(input_theta, input_phi):
    """
    Convert spherical coordinates between Cosima system (theta, phi) and TASA system (theta, phi).
    Note: Inverse the X and the Z axis.
    """
    output_theta = 180.0 - input_theta
    output_phi = (180.0 - input_phi) % 360.0
    return output_theta, output_phi


#----- Spectral model functions -----#
def SpectrumModel_CPL(E, alpha, E_peak):
    return E**alpha * np.exp(- (E * (2 + alpha)) / (E_peak))    # Ignoring the normalization coefficient


#----- DataFrame manipulation functions -----#
def convert_DFcolumn_PN_to_MS(df, rename_dict=None, final_order=None):
    """
    Rename and reorder detector columns in a DataFrame (reverse of convert_DFcolumn_MS_to_PN),
    with fully customizable input/output column names.

    Parameters
    ----------
    df : pandas.DataFrame
        Input DataFrame containing columns to be renamed.

    rename_dict : dict, optional
        Dictionary mapping current column names → new names.
        Example:
            {
                "PP SRC Count": "M1 SRC Count",
                "PT SRC Count": "M2 SRC Count",
                "PB SRC Count": "M3 SRC Count",
                "PN SRC Count": "M4 SRC Count",
                "NN SRC Count": "S1 SRC Count",
                "NT SRC Count": "S2 SRC Count",
                "NB SRC Count": "S3 SRC Count",
                "NP SRC Count": "S4 SRC Count"
            }
        If None, uses default mapping (PN → MS).

    final_order : list of str, optional
        Desired final order of the renamed columns.
        Example:
            ["M1 SRC Count", "M2 SRC Count", "M3 SRC Count", "M4 SRC Count",
             "S1 SRC Count", "S2 SRC Count", "S3 SRC Count", "S4 SRC Count"]
        If None, it will use the order of rename_dict values.

    Returns
    -------
    pandas.DataFrame
        DataFrame with renamed and reordered detector columns.
    """

    import pandas as pd

    # Default mapping (PN → MS)
    if rename_dict is None:
        rename_dict = {
            "PP": "M1", "PT": "M2", "PB": "M3", "PN": "M4",
            "NN": "S1", "NT": "S2", "NB": "S3", "NP": "S4"
        }

    # ---- Rename columns ----
    df = df.rename(columns=rename_dict)

    # ---- Determine final order ----
    if final_order is None:
        final_order = list(rename_dict.values())

    # ---- Reorder columns ----
    cols_in_df = list(df.columns)
    available_cols = [col for col in final_order if col in cols_in_df]

    if not available_cols:
        raise ValueError("None of the target columns were found in the DataFrame after renaming.")

    start_idx = min(cols_in_df.index(col) for col in available_cols)
    end_idx = start_idx + len(available_cols)

    df_slice = df[available_cols]
    df = pd.concat([df.iloc[:, :start_idx], df_slice, df.iloc[:, end_idx:]], axis=1)

    return df


#----- Other utility functions -----#
def wrap_ra_to_center(ra_deg, center_deg):
    """
    Rotate RA so that center_deg becomes the center at 0, 
    result is in the range [-180, 180].
    """
    return ((ra_deg - center_deg + 180) % 360) - 180


def save_points_inside_outer_contour(contour, table_ra, table_dec, table_value, output_filename="points_inside_outer_contour.csv"):
    """
    Extract scatter points inside the outermost contour (last level)
    from an existing contour object and save them into a CSV file.
    
    Parameters:
    -----------
    contour : matplotlib.contour.QuadContourSet
        The existing tricontour object
    table_ra : array-like
        RA coordinates in degrees
    table_dec : array-like
        Dec coordinates in degrees
    table_value : array-like
        Values associated with each (RA, Dec) point
    output_filename : str
        Name of the CSV file to save the points
    """
    # Convert scatter points to (x, y) coordinates in radians
    points = np.column_stack((
        table_ra * (np.pi/180) - np.pi,
        table_dec * (np.pi/180)
    ))
    
    # Use only the outermost (last) contour level
    level = contour.levels[-1]  # e.g. 3-sigma
    collection = contour.collections[-1]
    paths = collection.get_paths()
    
    if len(paths) == 0:
        print(f"Level {level} has no contour path")
        return
    
    # Take the first path as the outermost polygon
    outer_path = paths[0].vertices
    polygon = Path(outer_path)
    
    # Determine which points are inside the polygon
    inside_mask = polygon.contains_points(points)
    ra_inside = table_ra[inside_mask]
    dec_inside = table_dec[inside_mask]
    val_inside = table_value[inside_mask]
    
    # Save points inside the outermost contour
    df_inside = pd.DataFrame({
        "ra_deg": ra_inside,
        "dec_deg": dec_inside,
        "chi_squared": val_inside
    })
    df_inside.to_csv(output_filename, index=False)
    print(f"Outermost level {level:.2f}: {len(df_inside)} points saved to {output_filename}")


def process_simfile_for_detector_count(file_path):
    """
    Process a .sim file to extract detector count information.

    Input: path to the .sim file
    Returns a 2D array with the first two column as theta and phi; the next columns as detector counts.

    Note: 
    - Mass model: GTM ver.4
    - Energy threshold: 15 keV
    - Energy range for counting: 50-300 keV
    """
    extracted_data = []
    #angle = ""

    with gzip.open(file_path, 'rt') as file:
        # Extract the data as [mark, x, y, z, energy]
        previous_line = None
        mark = 0

        for line in file:
            if line.startswith("B"):        # "BeamType FarFieldPointSource"-> theta, phi
                _, _, theta_str, phi_str = line.split()
                theta = int(float(theta_str))
                phi = int(float(phi_str))
                #angle = f"({theta}, {phi})"

            if line.startswith("H"):        # "HTsim"
                # Group by event(mark)
                if previous_line != None and not previous_line.startswith("H"):
                    mark += 1

                data_items = line.split(';')

                if float(data_items[4]) > 15:    # 15 keV threshold
                    values = [mark] + [float(item) for item in data_items[1:5]]
                    extracted_data.append(values)

            previous_line = line

    column_names = ["mark", "x", "y", "z", "energy"]
    HitInfo = pd.DataFrame(extracted_data, columns=column_names)

    # Determine detecter counts
    ## Change the number of the detectors
    event_detector_counter = np.zeros(8)    # for single event
    total_detector_counter = np.zeros(8)
    energy_detector_counter = np.zeros(8)   # for single event
    previous_mark = None

    for index, row in HitInfo.iterrows():
        current_mark = row['mark']

        # Add up event count into total count
        if previous_mark != None and current_mark != previous_mark:
            non_zero_indices = np.nonzero(event_detector_counter)[0]

            for index_in_non_zero, original_index in enumerate(non_zero_indices):      # only traverses non-zero elements
                if 50 <= energy_detector_counter[original_index] <= 300:     # Regular energy range: 50~300 keV
                    total_detector_counter[original_index] += 1
            # all single-event elements return to zero
            event_detector_counter = np.zeros(8)
            energy_detector_counter = np.zeros(8)


        ## Single-hit count algorithm (needs to be changed if the position of the detectors are modified)
        # M1,2,3,4-> detector 0~3; S1,2,3,4-> detector 4~7
        # Algorithm for GTM mass model ver.4
        if row['z'] < -25:
            if row['z'] < -44:
                event_detector_counter[2] += 1
                energy_detector_counter[2] += row['energy']
            elif row['z'] > -37:
                event_detector_counter[1] += 1
                energy_detector_counter[1] += row['energy']
            else:
                if row['x'] > 38:
                    event_detector_counter[3] += 1
                    energy_detector_counter[3] += row['energy']
                else:
                    event_detector_counter [0] += 1
                    energy_detector_counter [0] += row['energy']
        else:
            if row['z'] < -11:
                event_detector_counter[6] += 1
                energy_detector_counter[6] += row['energy']
            elif row['z'] > -4:
                event_detector_counter[5] += 1
                energy_detector_counter[5] += row['energy']
            else:
                if row['x'] > 36:
                    event_detector_counter [4] += 1
                    energy_detector_counter [4] += row['energy']
                else:
                    event_detector_counter[7] += 1
                    energy_detector_counter[7] += row['energy']

        previous_mark = current_mark

    total_detector_counter_with_angle = np.concatenate(([theta, phi], total_detector_counter))[np.newaxis, :]

    return total_detector_counter_with_angle
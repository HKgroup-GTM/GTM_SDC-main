import pandas as pd
from matplotlib.path import Path
import numpy as np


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


#----- Spectral model functions -----#
def SpectrumModel_CPL(E, alpha, E_peak):
    return E**alpha * np.exp(- (E * (2 + alpha)) / (E_peak))    # Ignoring the normalization coefficient


#----- Other utility functions -----#
def wrap_ra_to_center(ra_deg, center_deg):
    """
    Rotate RA so that center_deg becomes the center at 0, 
    result is in the range [-180, 180].
    """
    return ((ra_deg - center_deg + 180) % 360) - 180


def save_points_inside_outer_contour(contour, table_ra, table_dec, output_filename="points_inside_outer_contour.csv"):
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
    
    # Save points inside the outermost contour
    df_inside = pd.DataFrame({
        "ra_deg": ra_inside,
        "dec_deg": dec_inside
    })
    df_inside.to_csv(output_filename, index=False)
    print(f"Outermost level {level:.2f}: {len(df_inside)} points saved to {output_filename}")


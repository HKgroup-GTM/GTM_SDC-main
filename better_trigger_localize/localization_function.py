import pandas as pd
from matplotlib.path import Path


def save_points_inside_contour_from_obj(contour, table_ra, table_dec, output_prefix="points_inside"):
    """
    Extract scatter points inside the outer polygon of each contour level
    from an existing contour object and save them into CSV files.
    
    Parameters:
    -----------
    contour : matplotlib.contour.QuadContourSet
        The existing tricontour object
    table_ra : array-like
        RA coordinates in degrees
    table_dec : array-like
        Dec coordinates in degrees
    output_prefix : str
        Prefix of the CSV filename, will append the contour level,
        e.g., points_inside_12.30.csv
    """
    import numpy as np
    
    # Convert scatter points to (x, y) coordinates in radians
    points = np.column_stack((
        table_ra * (np.pi/180) - np.pi,
        table_dec * (np.pi/180)
    ))
    
    # Loop over each contour level
    for level_idx, level in enumerate(contour.levels):
        collection = contour.collections[level_idx]
        paths = collection.get_paths()
        
        if len(paths) == 0:
            print(f"Level {level} has no contour path")
            continue
        
        # Take the first path as the outermost contour polygon
        outer_path = paths[0].vertices
        polygon = Path(outer_path)
        
        # Determine which points are inside the polygon
        inside_mask = polygon.contains_points(points)
        ra_inside = table_ra[inside_mask]
        dec_inside = table_dec[inside_mask]
        chi_inside = np.array(contour.cvalues)[inside_mask] if hasattr(contour, 'cvalues') else None
        
        # Save points inside the contour to CSV
        df_inside = pd.DataFrame({
            "ra_deg": ra_inside,
            "dec_deg": dec_inside
        })
        if chi_inside is not None:
            df_inside["chi_square"] = chi_inside
        
        output_filename = f"{output_prefix}_{level:.2f}.csv"
        df_inside.to_csv(output_filename, index=False)
        print(f"Level {level:.2f}: {len(df_inside)} points saved to {output_filename}")
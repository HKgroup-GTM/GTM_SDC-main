#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
比較新舊 code 輸出的 CSV（單列數據），計算第 5 欄 ~ 第 100 欄之間的
relative difference (%)，並輸出每個 test case 的最大 / 最小差異值。

relative difference (%) = (new - old) / old * 100
"""

import os
import numpy as np
import pandas as pd

# ============================================================
# 使用者設定區：請在這裡填入 6 個 case 的檔案路徑
# ============================================================

CASES = [
    # (case 名稱, 舊 code 的 CSV, 新 code 的 CSV)
    ("4e-05_135_120_alpha-0p5_Ep100", "./2.trigger/trigger_output_4e-05_135_120_self-defined_alpha-0p5_Ep100_6bins.csv", "./2.trigger/trigger_output_4e-05_135_120_self-defined_alpha-0p5_Ep100_6bins_for_thesis_appendix_v2.csv")
]

OUTPUT_CSV = "reldiff_4e-05_135_120_alpha-0p5_Ep100_0922.csv"

# 要比較的欄位範圍（1-based，含頭含尾）：第 5 欄 ~ 第 100 欄
COL_START = 5
COL_END = 100
NEW_COL_OFFSET = 16

# 預期的起訖欄位名稱，僅用來檢查欄位有沒有對齊（對不上只會警告，不會中斷）
EXPECTED_FIRST_COL = "NN SRC Count (50-100keV)"
EXPECTED_LAST_COL = "PB BKG Count (350-500keV)"

# True  -> 以絕對值 |rel diff| 取最大 / 最小
# False -> 保留正負號，最大 = 最正的差異，最小 = 最負的差異
USE_ABS = False

# ============================================================


def load_row(path):
    """讀取單列數據的 CSV，回傳 (欄位名稱 list, 數值 Series)。"""
    df = pd.read_csv(path)
    if len(df) == 0:
        raise ValueError(f"{path} 沒有數據列")
    if len(df) > 1:
        print(f"  [警告] {os.path.basename(path)} 有 {len(df)} 列數據，只取第 1 列")
    return list(df.columns), df.iloc[0]


def compare_case(name, old_path, new_path):
    cols_old, row_old = load_row(old_path)
    cols_new, row_new = load_row(new_path)

    # 依欄位位置切出第 COL_START ~ COL_END 欄
    #sel_old = cols_old[COL_START - 1:COL_END]
    #sel_new = cols_new[COL_START - 1:COL_END]
    #
    #if sel_old != sel_new:
    #    print(f"  [警告] {name}: 新舊檔案的欄位名稱不完全一致，改以欄位位置對應")
    #if sel_old[0] != EXPECTED_FIRST_COL or sel_old[-1] != EXPECTED_LAST_COL:
    #    print(f"  [警告] {name}: 欄位範圍與預期不同 "
    #          f"(實際: {sel_old[0]} ~ {sel_old[-1]})")
    # 依欄位位置切出第 COL_START ~ COL_END 欄（新檔往後平移 NEW_COL_OFFSET 欄）
    sel_old = cols_old[COL_START - 1:COL_END]
    sel_new = cols_new[COL_START - 1 + NEW_COL_OFFSET:COL_END + NEW_COL_OFFSET]

    if len(sel_old) != len(sel_new):
        raise ValueError(f"{name}: 新舊檔案選取的欄位數不同 "
                         f"(舊: {len(sel_old)}, 新: {len(sel_new)})，請檢查欄位數或偏移量")
    if sel_old != sel_new:
        print(f"  [警告] {name}: 新舊檔案的欄位名稱不完全一致，改以欄位位置對應")

    old_vals = pd.to_numeric(row_old[sel_old], errors="coerce").to_numpy(dtype=float)
    new_vals = pd.to_numeric(row_new[sel_new], errors="coerce").to_numpy(dtype=float)

    # old = 0 或非數值的欄位無法計算 relative difference，跳過
    valid = np.isfinite(old_vals) & np.isfinite(new_vals) & (old_vals != 0)
    n_skipped = int((~valid).sum())
    if n_skipped:
        skipped_names = [c for c, v in zip(sel_old, valid) if not v]
        print(f"  [警告] {name}: 跳過 {n_skipped} 欄（分母為 0 或非數值）: "
              f"{', '.join(skipped_names[:5])}"
              f"{' ...' if n_skipped > 5 else ''}")

    if not valid.any():
        raise ValueError(f"{name}: 沒有任何可比較的欄位")

    rel = (new_vals[valid] - old_vals[valid]) / old_vals[valid] * 100.0
    names = [c for c, v in zip(sel_old, valid) if v]

    key = np.abs(rel) if USE_ABS else rel
    i_max = int(np.argmax(key))
    i_min = int(np.argmin(key))

    # count 的差異：一律取絕對值 |new - old|
    # 不需要除法，所以 old = 0 的欄位也能納入
    num = np.isfinite(old_vals) & np.isfinite(new_vals)
    diff = np.abs(new_vals[num] - old_vals[num])
    names_num = [c for c, v in zip(sel_old, num) if v]

    j_max = int(np.argmax(diff))
    j_min = int(np.argmin(diff))

    return {
        "case": name,
        "max_rel_diff(%)": rel[i_max],
        "max_diff_column": names[i_max],
        "min_rel_diff(%)": rel[i_min],
        "min_diff_column": names[i_min],
        "max_count_diff": diff[j_max],
        "max_count_diff_column": names_num[j_max],
        "min_count_diff": diff[j_min],
        "min_count_diff_column": names_num[j_min],
        "n_compared": int(valid.sum()),
        "n_skipped": n_skipped,
        "n_count_compared": int(num.sum()),
    }


def main():
    results = []
    for name, old_path, new_path in CASES:
        print(f"處理 {name} ...")
        results.append(compare_case(name, old_path, new_path))

    out = pd.DataFrame(results)
    out.to_csv(OUTPUT_CSV, index=False, float_format="%.6g")

    print(f"\n已輸出: {OUTPUT_CSV}\n")
    print(out.to_string(index=False))


if __name__ == "__main__":
    main()
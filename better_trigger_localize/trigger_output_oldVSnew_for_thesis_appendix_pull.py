#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
比較新舊演算法輸出的 CSV（單列數據），逐欄計算第 COL_START ~ COL_END 欄
（共 96 欄 energy bin count）的差異，輸出成「每個欄位一列」的 CSV。

pull (sigma)  = (new - old) / sqrt(old + new)
rel_diff (%)  = (new - old) / old * 100

注意：pull 假設新舊兩組為彼此獨立的原始（未加權、未歸一化）Poisson 計數。
"""

import os
import re
import numpy as np
import pandas as pd

# ============================================================
# 使用者設定區
# ============================================================

OLD_CSV = "./2.trigger/trigger_output_4e-05_135_120_self-defined_alpha-0p5_Ep100_6bins.csv"
NEW_CSV = "./2.trigger/trigger_output_4e-05_135_120_self-defined_alpha-0p5_Ep100_6bins_for_thesis_appendix_v2.csv"

OUTPUT_CSV = "trigger_pull_4e-05_135_120_alpha-0p5_Ep100_0922.csv"

# 要比較的欄位範圍（1-based，含頭含尾）：第 5 欄 ~ 第 100 欄
COL_START = 5
COL_END = 100
# 新檔的對應欄位往後平移幾欄
NEW_COL_OFFSET = 16

# 預期的起訖欄位名稱，僅用來檢查欄位有沒有對齊（對不上只會警告，不會中斷）
EXPECTED_FIRST_COL = "NN SRC Count (50-100keV)"
EXPECTED_LAST_COL = "PB BKG Count (350-500keV)"

# ============================================================


def load_row(path):
    """讀取單列數據的 CSV，回傳 (欄位名稱 list, 數值 Series)。"""
    df = pd.read_csv(path)
    if len(df) == 0:
        raise ValueError(f"{path} 沒有數據列")
    if len(df) > 1:
        print(f"  [警告] {os.path.basename(path)} 有 {len(df)} 列數據，只取第 1 列")
    return list(df.columns), df.iloc[0]


COL_NAME_PATTERN = re.compile(r"^\s*(\S+)\s+(SRC|BKG)\b.*\(([^)]*)\)\s*$")


def split_col_name(name):
    """把 'NN SRC Count (50-100keV)' 拆成 ('NN', 'SRC', '50-100keV')。
    格式不符時回傳 (None, None, None)。"""
    m = COL_NAME_PATTERN.match(str(name))
    return m.groups() if m else (None, None, None)


def main():
    cols_old, row_old = load_row(OLD_CSV)
    cols_new, row_new = load_row(NEW_CSV)

    # 依欄位位置切出要比較的欄位（新檔往後平移 NEW_COL_OFFSET 欄）
    sel_old = cols_old[COL_START - 1:COL_END]
    sel_new = cols_new[COL_START - 1 + NEW_COL_OFFSET:COL_END + NEW_COL_OFFSET]

    n_expected = COL_END - COL_START + 1
    if len(sel_old) != n_expected or len(sel_new) != n_expected:
        raise ValueError(f"選取的欄位數不對（預期 {n_expected}，"
                         f"舊: {len(sel_old)}, 新: {len(sel_new)}），請檢查欄位數或偏移量")

    if sel_old[0] != EXPECTED_FIRST_COL or sel_old[-1] != EXPECTED_LAST_COL:
        print(f"  [警告] 舊檔欄位範圍與預期不同 (實際: {sel_old[0]} ~ {sel_old[-1]})")

    mismatch = [(a, b) for a, b in zip(sel_old, sel_new) if a != b]
    if mismatch:
        print(f"  [警告] 有 {len(mismatch)} 欄新舊名稱不一致（以欄位位置對應），前幾筆：")
        for a, b in mismatch[:5]:
            print(f"      舊: {a}  <->  新: {b}")

    old_counts = pd.to_numeric(row_old[sel_old], errors="coerce")
    new_counts = pd.to_numeric(row_new[sel_new], errors="coerce")
    old_vals = old_counts.to_numpy(dtype=float)
    new_vals = new_counts.to_numpy(dtype=float)

    with np.errstate(divide="ignore", invalid="ignore"):
        diff = new_vals - old_vals
        pull = diff / np.sqrt(old_vals + new_vals)
        rel_diff = diff / old_vals * 100.0

    # 無法計算的（old + new = 0、old = 0、非數值）一律填 NaN
    pull[~np.isfinite(pull)] = np.nan
    rel_diff[~np.isfinite(rel_diff)] = np.nan

    parsed = [split_col_name(c) for c in sel_old]
    bad = [c for c, p in zip(sel_old, parsed) if p[0] is None]
    if bad:
        print(f"  [警告] 有 {len(bad)} 個欄位名稱無法拆解（填空白），前幾筆: "
              f"{', '.join(map(str, bad[:5]))}")

    out = pd.DataFrame({
        "detector": [p[0] for p in parsed],
        "type": [p[1] for p in parsed],
        "energy_bin": [p[2] for p in parsed],
        "old_count": old_counts.to_numpy(),
        "new_count": new_counts.to_numpy(),
        "pull(sigma)": pull,
        "rel_diff(%)": rel_diff,
    })
    out.to_csv(OUTPUT_CSV, index=False)

    # ---- 終端機摘要 ----
    abs_pull = np.abs(pull)
    n_nan = int(np.isnan(pull).sum())
    print(f"\n已輸出: {OUTPUT_CSV}（{len(out)} 列）")
    if n_nan:
        print(f"  pull 無法計算的欄位: {n_nan}")
    if np.isfinite(abs_pull).any():
        i_max = int(np.nanargmax(abs_pull))
        print(f"  最大 |pull| = {abs_pull[i_max]:.3f} sigma  ({sel_old[i_max]})")
        print(f"  |pull| > 2 的欄位數: {int(np.nansum(abs_pull > 2))}")
        print(f"  |pull| > 3 的欄位數: {int(np.nansum(abs_pull > 3))}")


if __name__ == "__main__":
    main()
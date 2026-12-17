#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
讀取 compare_pull.py 輸出的 CSV，產生 SRC 與 BKG 兩個 LaTeX 表格（.tex）。

表格結構：
  - 每個 detector 佔一大列，內含兩小列（舊 / 新演算法的 count）
  - 每個 energy bin 佔兩欄：Counts（兩小列）+ Pull（跨兩小列合併）
  - booktabs 學術風格，無垂直線

LaTeX preamble 需要：
  \\usepackage{booktabs}
  \\usepackage{multirow}
"""

import math
import pandas as pd

# ============================================================
# 使用者設定區
# ============================================================

INPUT_CSV = "/Users/jillianwu/Documents/GTM_SDC-main/better_trigger_localize/trigger_pull_4e-05_135_120_alpha-0p5_Ep100_0922.csv"

OUTPUT_TEX = {
    "SRC": "table_pull_src.tex",
    "BKG": "table_pull_bkg.tex",
}

PULL_DEF = (r"The pull is defined as "
            r"$(N_\mathrm{new}-N_\mathrm{old})/\sqrt{N_\mathrm{new}+N_\mathrm{old}}$, "
            r"in units of $\sigma$.")

CAPTION = {
    "SRC": r"Comparison of source counts in each energy bin between the previous "
           r"and revised algorithms. " + PULL_DEF,
    "BKG": r"Comparison of background counts in each energy bin between the previous "
           r"and revised algorithms. " + PULL_DEF,
}

LABEL = {
    "SRC": "tab:pull_src",
    "BKG": "tab:pull_bkg",
}

# 小列的標籤
OLD_NAME = "Previous"
NEW_NAME = "Revised"

# count 若非整數時顯示的小數位數；pull 的小數位數
COUNT_DECIMALS = 1
PULL_DECIMALS = 2

# 表格字體大小與欄距（表格太寬時可改 \scriptsize、2pt）
FONT_SIZE = r"\footnotesize"
TABCOLSEP = "3pt"

# True -> 用 adjustbox 包住表格，超過版面寬度時才等比例縮小（不會放大）
#         需在 preamble 加 \usepackage{adjustbox}
FIT_TO_WIDTH = True

# ============================================================


def is_missing(v):
    return v is None or (isinstance(v, float) and math.isnan(v))


def fmt_count(v):
    """整數用千分位細空格（12\\,345），非整數保留 COUNT_DECIMALS 位。"""
    if is_missing(v):
        return "--"
    v = float(v)
    if v.is_integer():
        return f"{int(v):,}".replace(",", r"\,")
    return f"{v:,.{COUNT_DECIMALS}f}".replace(",", r"\,")


def fmt_pull(v):
    """顯示正負號，放在數學模式讓負號正確排版。"""
    if is_missing(v):
        return "--"
    return f"${float(v):+.{PULL_DECIMALS}f}$"


def fmt_bin(b):
    """'50-100keV' -> '50--100'（單位 keV 放在表頭）。"""
    return str(b).replace("keV", "").strip().replace("-", "--")


def make_table(df, kind):
    sub = df[df["type"] == kind]
    if sub.empty:
        raise ValueError(f"CSV 中沒有 type = {kind} 的資料")

    # 保留 CSV 中出現的順序
    detectors = list(dict.fromkeys(sub["detector"]))
    bins = list(dict.fromkeys(sub["energy_bin"]))
    data = sub.set_index(["detector", "energy_bin"]).to_dict("index")

    n_bins = len(bins)
    L = []
    L.append(r"\begin{table}[htbp]")
    L.append(r"  \centering")
    L.append(rf"  \caption{{{CAPTION[kind]}}}")
    L.append(rf"  \label{{{LABEL[kind]}}}")
    L.append(rf"  {FONT_SIZE}")
    L.append(rf"  \setlength{{\tabcolsep}}{{{TABCOLSEP}}}")
    if FIT_TO_WIDTH:
        L.append(r"  \begin{adjustbox}{max width=\linewidth}")
    L.append(rf"  \begin{{tabular}}{{ll*{{{n_bins}}}{{rr}}}}")
    L.append(r"    \toprule")

    # 表頭第一列：energy bin
    head1 = [r"\multirow{2}{*}{Detector}", r"\multirow{2}{*}{Version}"]
    head1 += [rf"\multicolumn{{2}}{{c}}{{{fmt_bin(b)} keV}}" for b in bins]
    L.append("    " + " & ".join(head1) + r" \\")
    cmid = " ".join(rf"\cmidrule(lr){{{3 + 2 * i}-{4 + 2 * i}}}" for i in range(n_bins))
    L.append("    " + cmid)

    # 表頭第二列：Counts / Pull
    head2 = ["", ""] + [r"Counts", r"Pull"] * n_bins
    L.append("    " + " & ".join(head2) + r" \\")
    L.append(r"    \midrule")

    for k, det in enumerate(detectors):
        row_old = [rf"\multirow{{2}}{{*}}{{{det}}}", OLD_NAME]
        row_new = ["", NEW_NAME]
        for b in bins:
            r = data.get((det, b))
            if r is None:
                row_old += ["--", r"\multirow{2}{*}{--}"]
                row_new += ["--", ""]
                continue
            row_old += [fmt_count(r["old_count"]),
                        rf"\multirow{{2}}{{*}}{{{fmt_pull(r['pull(sigma)'])}}}"]
            row_new += [fmt_count(r["new_count"]), ""]
        L.append("    " + " & ".join(row_old) + r" \\")
        L.append("    " + " & ".join(row_new) + r" \\")
        if k != len(detectors) - 1:
            L.append(r"    \addlinespace")

    L.append(r"    \bottomrule")
    L.append(r"  \end{tabular}")
    if FIT_TO_WIDTH:
        L.append(r"  \end{adjustbox}")
    L.append(r"\end{table}")
    return "\n".join(L) + "\n"


def main():
    df = pd.read_csv(INPUT_CSV)
    for kind, path in OUTPUT_TEX.items():
        tex = make_table(df, kind)
        with open(path, "w", encoding="utf-8") as f:
            f.write(tex)
        print(f"已輸出: {path}")


if __name__ == "__main__":
    main()
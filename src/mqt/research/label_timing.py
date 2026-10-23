"""按股票真实行情索引生成的标签到期日隔离训练和定权信息。"""

from __future__ import annotations

import pandas as pd


def label_end_dates(panel: pd.DataFrame) -> pd.Series:
    """缺失元数据不能证明无前视；旧面板须重新构建。"""
    if "label_end" not in panel:
        raise ValueError("面板缺少 label_end：请重新构建含标签到期日的面板")
    ends = pd.to_datetime(panel["label_end"], errors="coerce")
    dates = pd.to_datetime(panel["date"], errors="coerce")
    known = panel["fwd_ret"].notna()
    if dates.isna().any() or (known & ends.isna()).any():
        raise ValueError("标签到期日缺失或无效，无法验证训练边界")
    if (known & (ends <= dates)).any():
        raise ValueError("标签到期日必须晚于因子截面日")
    return ends


def mature_labels(panel: pd.DataFrame, as_of: object) -> pd.DataFrame:
    """当日收盘才到期的标签也隔离，训练信息严格早于决策日。"""
    ends = label_end_dates(panel)
    return panel.loc[panel["fwd_ret"].notna() & (ends < pd.Timestamp(as_of))].copy()


def section_label_ends(panel: pd.DataFrame) -> pd.Series:
    """完整截面 IC 仅在所有参与计算的标签均到期后可用于定权。"""
    ends = label_end_dates(panel)
    return ends[panel["fwd_ret"].notna()].groupby(panel.loc[panel["fwd_ret"].notna(), "date"]).max()

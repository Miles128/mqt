"""截面研究：面板构建 / 持久化缓存 / IC 与 ML 统计（facade）。

实现拆分：
- panel_builder：全市场逐股月末截面计算 + forkserver 并行
- panel_cache：因子面板持久化缓存（重复挖掘秒回 + 数据更新增量）
- ic_report：截面 IC 报告 + 截面 ML
"""

from mqt.research.ic_report import (
    cross_sectional_ic_report,
    cross_sectional_ml,
)
from mqt.research.panel_builder import (
    PanelRow,
    build_panel,
)
from mqt.research.panel_cache import (  # noqa: F401  # 私有符号由测试直接引用（tests/research/test_panel_cache.py）
    _panel_row_pack,
    _panel_row_unpack,
    _params_fp,
    build_panel_cached,
)

__all__ = [
    "PanelRow",
    "build_panel",
    "build_panel_cached",
    "cross_sectional_ic_report",
    "cross_sectional_ml",
]

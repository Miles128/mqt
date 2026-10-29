# 回测执行约束（涨跌停/停牌/整手）实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 回测（单标的 vbt 链 + 组合 combo 链）模拟涨跌停不可成交、停牌、整手约束，信号顺延至可成交日，默认开启并记录口径。

**Architecture:** 复用 `research/tradable.py` 的板块阈值（`limit_up_threshold`，含创业板 2020-08 改革与北交所制度日期）新增执行日判定；新模块 `backtest/executable.py` 提供信号顺延与整手股数；`engine.py` 两遍收敛接入；`panel_builder` 在截面面板携带执行日可成交标志（缓存版本 v8→v9），`factor_combo.monthly_rebalance` 按月应用买入顺延/卖出保留。

**Tech Stack:** Python 3.12, pandas, vectorbt 0.28, FastAPI, pytest（合成数据，不联网）。

**Spec:** `docs/superpowers/specs/2026-10-30-backtest-execution-constraints-design.md`

## Global Constraints

- 测试一律用合成数据，禁止联网（`uv run pytest tests/ -q` 必须离线可跑）。
- 阈值判定复用 `limit_up_threshold`（返回小数：主板 0.10、创业/科创 0.20、北交所 0.30、港股 None），**不使用**设计文档中写的 9.8/19.8 缓冲——既有审计过的惯例是精确阈值 + 1e-4 epsilon（见 `tradable.is_tradable_bar`），开盘判定沿用同一惯例。
- `change_pct` 列在库中恒为 NULL（sina 主源无「涨跌幅」列，仅东财降级分支带，见 `panel_builder.py:95-96` 注释）；所有判定基于 qfq 价格推导，除权日失真为已知近似，不特殊处理。
- 每个任务结束跑 `uv run pytest tests/ -q` 全绿 + `uv run ruff check src/ tests/` 通过后单独 commit。
- 提交信息用中文、conventional commits 前缀（`feat:` / `fix:` / `test:` / `docs:`）。

---

### Task 1: `tradable.py` 执行日可成交判定原语

**Files:**
- Modify: `src/mqt/research/tradable.py`（在 `is_tradable_bar` 后追加）
- Test: `tests/research/test_tradable.py`（已存在，追加用例）

**Interfaces:**
- Consumes: `limit_up_threshold(symbol, *, date)`（同文件，已实现）
- Produces:
  ```python
  def exec_day_flags(
      symbol: str, *, open_: object, prev_close: object, volume: object, date: object = None
  ) -> tuple[bool, bool]:
      """执行日（信号次日开盘）可成交性 → (can_buy, can_sell)。"""
  ```
  Task 2/5 依赖此签名。

- [ ] **Step 1: 写失败测试**

在 `tests/research/test_tradable.py` 末尾追加：

```python
def test_exec_day_flags_block_limit_up_open():
    from mqt.research.tradable import exec_day_flags

    # 主板：开盘 +10% → 不可买、可卖
    assert exec_day_flags("600000", open_=11.0, prev_close=10.0, volume=1e6) == (False, True)
    # 开盘 +9.9% → 可买（未触板）
    assert exec_day_flags("600000", open_=10.99, prev_close=10.0, volume=1e6) == (True, True)


def test_exec_day_flags_block_limit_down_open():
    from mqt.research.tradable import exec_day_flags

    assert exec_day_flags("600000", open_=9.0, prev_close=10.0, volume=1e6) == (True, False)


def test_exec_day_flags_volume_zero_blocked_both_sides():
    from mqt.research.tradable import exec_day_flags

    assert exec_day_flags("600000", open_=10.0, prev_close=10.0, volume=0) == (False, False)
    assert exec_day_flags("600000", open_=10.0, prev_close=10.0, volume=None) == (False, False)


def test_exec_day_flags_chinext_reform_date():
    from mqt.research.tradable import exec_day_flags

    # 2020-08-24 前创业板 10%，之后 20%
    assert exec_day_flags("300750", open_=11.0, prev_close=10.0, volume=1e6,
                          date="2020-01-05") == (False, True)
    assert exec_day_flags("300750", open_=11.0, prev_close=10.0, volume=1e6,
                          date="2021-01-05") == (True, True)


def test_exec_day_flags_hk_no_limit():
    from mqt.research.tradable import exec_day_flags

    assert exec_day_flags("hk00700", open_=110.0, prev_close=100.0, volume=1e6) == (True, True)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `uv run pytest tests/research/test_tradable.py -q`
Expected: FAIL（`ImportError: cannot import name 'exec_day_flags'`）

- [ ] **Step 3: 最小实现**

`src/mqt/research/tradable.py` 的 `is_tradable_bar` 之后追加：

```python
def exec_day_flags(
    symbol: str, *, open_: object, prev_close: object, volume: object, date: object = None
) -> tuple[bool, bool]:
    """执行日（信号次日开盘）可成交性 → (can_buy, can_sell)。

    开盘涨幅 ≥ 涨停阈值 → 不可买；开盘跌幅 ≥ 跌停阈值 → 不可卖；
    零成交/停牌 → 双边不可。阈值随板块与制度日期变化（limit_up_threshold）。
    港股无涨跌停，只查成交量。价格数据缺失时保守按不可成交处理。
    qfq 开盘/前收在除息日会失真，属已知近似（同 is_tradable_bar 的口径声明）。
    """
    try:
        vol = float(volume)
    except (TypeError, ValueError):
        return (False, False)
    if vol != vol or vol <= 0:
        return (False, False)
    threshold = limit_up_threshold(symbol, date=date)
    if threshold is None:
        return (True, True)
    try:
        op, pc = float(open_), float(prev_close)
    except (TypeError, ValueError):
        return (False, False)
    if pc <= 0:
        return (False, False)
    move = op / pc - 1.0
    return (move < threshold - 1e-4, move > -(threshold - 1e-4))
```

- [ ] **Step 4: 跑测试确认通过 + 全量回归**

Run: `uv run pytest tests/research/test_tradable.py tests/research/test_kernel_consistency.py -q && uv run pytest tests/ -q`
Expected: 全绿（Task 1 完成后 375 passed）

- [ ] **Step 5: Commit**

```bash
git add src/mqt/research/tradable.py tests/research/test_tradable.py
git commit -m "feat: 执行日可成交判定原语 exec_day_flags（涨跌停/停牌）"
```

---

### Task 2: `backtest/executable.py` —— 信号顺延 + 整手股数

**Files:**
- Create: `src/mqt/backtest/executable.py`
- Test: `tests/backtest/test_executable.py`

**Interfaces:**
- Consumes: 无（纯 pandas/numpy）
- Produces（Task 3 依赖）:
  ```python
  def defer_signals(
      entries: pd.Series, exits: pd.Series,
      can_buy: pd.Series, can_sell: pd.Series, *, max_wait: int = 3,
  ) -> tuple[pd.Series, pd.Series]:
      """entry 落在不可买日顺延至下一 can_buy 日（最多 max_wait 天，过期丢弃）；exit 同理。"""

  def lot_share_counts(equity: pd.Series, open_price: pd.Series, lot: int = 100) -> pd.Series:
      """逐 bar 可买整手股数：floor(前一 bar 权益 / 开盘价 / lot) * lot，与输入同索引。"""
  ```

- [ ] **Step 1: 写失败测试**

创建 `tests/backtest/test_executable.py`：

```python
"""执行约束原语测试：信号顺延与整手股数。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from mqt.backtest.executable import defer_signals, lot_share_counts


def _s(flags: list[bool]) -> pd.Series:
    return pd.Series(flags, dtype=bool)


def test_entry_deferred_to_next_tradable_day() -> None:
    entries = _s([True, False, False])
    exits = _s([False, False, False])
    can_buy = _s([False, True, True])
    can_sell = _s([True, True, True])
    e, x = defer_signals(entries, exits, can_buy, can_sell)
    assert e.tolist() == [False, True, False]
    assert not x.any()


def test_entry_dropped_after_max_wait() -> None:
    entries = _s([True, False, False, False, False])
    can_buy = _s([False, False, False, False, True])  # 第 5 天才可买，超 3 天
    can_sell = _s([True] * 5)
    e, _ = defer_signals(entries, _s([False] * 5), can_buy, can_sell, max_wait=3)
    assert not e.any()


def test_entry_survives_within_max_wait() -> None:
    entries = _s([True, False, False, False])
    can_buy = _s([False, False, False, True])  # 第 4 天可买，恰好在 3 天等待内
    e, _ = defer_signals(entries, _s([False] * 4), can_buy, _s([True] * 4))
    assert e.tolist() == [False, False, False, True]


def test_exit_deferred_on_limit_down() -> None:
    entries = _s([False] * 4)
    exits = _s([False, True, False, False])
    can_buy = _s([True] * 4)
    can_sell = _s([True, False, False, True])
    _, x = defer_signals(entries, exits, can_buy, can_sell)
    assert x.tolist() == [False, False, False, True]


def test_lot_share_counts_rounds_down_to_lot() -> None:
    idx = pd.bdate_range("2024-01-02", periods=3)
    equity = pd.Series([100_000.0, 101_000.0, 102_000.0], index=idx)
    open_ = pd.Series([30.0, 30.0, 30.0], index=idx)
    shares = lot_share_counts(equity, open_)
    # 首日用首行权益：100000/30 = 3333 股 → 3300 股
    assert shares.tolist() == [3300, 3300, 3400]


def test_lot_share_counts_zero_when_cannot_afford() -> None:
    idx = pd.bdate_range("2024-01-02", periods=2)
    equity = pd.Series([1_000.0, 1_000.0], index=idx)
    open_ = pd.Series([20.0, 20.0], index=idx)  # 一手 2000 > 1000
    assert lot_share_counts(equity, open_).tolist() == [0, 0]
```

- [ ] **Step 2: 跑测试确认失败**

Run: `uv run pytest tests/backtest/test_executable.py -q`
Expected: FAIL（`ModuleNotFoundError: mqt.backtest.executable`）

- [ ] **Step 3: 最小实现**

创建 `src/mqt/backtest/executable.py`：

```python
"""执行约束原语：信号顺延与整手股数。

可成交性判定（涨跌停/停牌）在 research.tradable.exec_day_flags；
本模块只做信号层处理，纯函数、无 I/O。
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _defer_one(mask: np.ndarray, can: np.ndarray, max_wait: int) -> np.ndarray:
    """单类信号顺延：mask 为 True 的 bar 若不可成交，挂单保留至下一可成交 bar。

    挂单期间出现新信号则旧挂单作废（新信号重新计时）——单标的全进全出
    场景下挂单期间不会有同向新信号，此近似不改变结果。
    """
    result = np.zeros(len(mask), dtype=bool)
    waiting = 0
    for i in range(len(mask)):
        if waiting and can[i]:
            result[i] = True
            waiting = 0
            continue
        if waiting:
            waiting += 1
            if waiting > max_wait:
                waiting = 0
            continue
        if mask[i]:
            if can[i]:
                result[i] = True
            else:
                waiting = 1
    return result


def defer_signals(
    entries: pd.Series,
    exits: pd.Series,
    can_buy: pd.Series,
    can_sell: pd.Series,
    *,
    max_wait: int = 3,
) -> tuple[pd.Series, pd.Series]:
    """entry 落在不可买日顺延至下一 can_buy 日（最多 max_wait 天，过期丢弃）；exit 同理。

    输入输出均与传入 Series 同索引、同长度。T+1 由日频 shift(1) 天然保证，
    本函数不额外处理。
    """
    e = _defer_one(
        entries.to_numpy(dtype=bool), can_buy.to_numpy(dtype=bool), max_wait
    )
    x = _defer_one(exits.to_numpy(dtype=bool), can_sell.to_numpy(dtype=bool), max_wait)
    return pd.Series(e, index=entries.index), pd.Series(x, index=exits.index)


def lot_share_counts(equity: pd.Series, open_price: pd.Series, lot: int = 100) -> pd.Series:
    """逐 bar 可买整手股数：floor(前一 bar 权益 / 开盘价 / lot) * lot。

    首日无前 bar，用首行权益（对应回测初始资金）。权益口径为前收盘盯市，
    与「信号次日开盘成交」的资金可用口径一致。
    """
    prev_equity = equity.shift(1)
    prev_equity.iloc[0] = equity.iloc[0]
    affordable = (prev_equity / open_price.replace(0, np.nan)).fillna(0.0)
    return (affordable // lot * lot).astype(int)
```

- [ ] **Step 4: 跑测试确认通过**

Run: `uv run pytest tests/backtest/test_executable.py -q`
Expected: 6 passed

- [ ] **Step 5: Commit**

```bash
git add src/mqt/backtest/executable.py tests/backtest/test_executable.py
git commit -m "feat: 信号顺延 defer_signals 与整手股数 lot_share_counts"
```

---

### Task 3: `engine.py` 接入执行约束（顺延 + 两遍收敛整手）

**Files:**
- Modify: `src/mqt/backtest/engine.py`
- Modify: `tests/backtest/test_engine.py`（既有小资金用例适配整手）
- Test: `tests/backtest/test_executable.py`（追加集成用例）

**Interfaces:**
- Consumes: `exec_day_flags`（Task 1）、`defer_signals` / `lot_share_counts`（Task 2）
- Produces:
  - `_run_common(..., execution_constraints: bool = True)` 新关键字参数
  - `run_backtest_with_signals(..., execution_constraints: bool = True)`
  - `run_backtest_on_df(..., execution_constraints: bool = True)`
  - `BacktestOut` 新增字段 `execution_constraints: bool = False`（Task 4 序列化用）
  - 模块级辅助 `_apply_execution_constraints(df_idx, symbol, entries, exits) -> (entries, exits)`

- [ ] **Step 1: 写失败测试**

`tests/backtest/test_executable.py` 末尾追加：

```python
def _frame(opens: list[float], closes: list[float], symbol: str = "600000") -> pd.DataFrame:
    n = len(opens)
    return pd.DataFrame(
        {
            "date": pd.bdate_range("2024-01-02", periods=n),
            "symbol": symbol,
            "open": opens,
            "high": [max(o, c) * 1.01 for o, c in zip(opens, closes)],
            "low": [min(o, c) * 0.99 for o, c in zip(opens, closes)],
            "close": closes,
            "volume": [1e6] * n,
        }
    )


def test_engine_defers_entry_on_limit_up_open() -> None:
    from mqt.backtest.engine import run_backtest_with_signals

    # 第 2 根开盘 +10%（10→11），entry 信号原在第 1 根（执行日=第 2 根）→ 顺延到第 3 根
    df = _frame([10.0, 11.0, 11.0, 11.0], [10.0, 11.0, 11.0, 11.0])
    out = run_backtest_with_signals(
        df,
        entries=pd.Series([True, False, False, False]),
        exits=pd.Series([False, False, False, True]),
        strategy_name="limit-up",
        fee=0,
        init_cash=100_000,
    )
    assert len(out.trades) == 1
    assert out.trades[0]["entry_date"] == str(df["date"].iloc[2])[:10]


def test_engine_lot_rounding() -> None:
    from mqt.backtest.engine import run_backtest_with_signals

    df = _frame([30.0, 30.0, 30.0], [30.0, 30.0, 30.0])
    out = run_backtest_with_signals(
        df,
        entries=pd.Series([True, False, False]),
        exits=pd.Series([False, False, True]),
        strategy_name="lot",
        fee=0,
        init_cash=100_000,
    )
    trade = out.trades[0]
    assert trade["size"] == 3300  # floor(100000/30/100)*100
    assert out.equity[-1]["value"] == 100_000  # 30 元买入卖出，无费用无盈亏


def test_engine_constraints_disabled_keeps_old_behavior() -> None:
    from mqt.backtest.engine import run_backtest_with_signals

    df = _frame([10.0, 11.0, 11.0, 11.0], [10.0, 11.0, 11.0, 11.0])
    out = run_backtest_with_signals(
        df,
        entries=pd.Series([True, False, False, False]),
        exits=pd.Series([False, False, False, True]),
        strategy_name="off",
        fee=0,
        init_cash=100_000,
        execution_constraints=False,
    )
    assert out.execution_constraints is False
    assert out.trades[0]["entry_date"] == str(df["date"].iloc[1])[:10]
```

同时修既有用例 `tests/backtest/test_engine.py::test_entry_exit_timing`（init_cash=1000、股价 20 → 买不起一手）：把 `init_cash=1000` 改为 `init_cash=100_000`，`out.equity[0]["value"] == 1000` 改 `== 100_000`，`out.equity[-1]["value"] == 1500` 改 `== 150_000`（买 5000 股 @20 全仓，30 卖出 → 150_000）。

- [ ] **Step 2: 跑测试确认失败**

Run: `uv run pytest tests/backtest/test_executable.py -q`
Expected: 3 个新用例 FAIL（`TypeError: unexpected keyword 'execution_constraints'` / entry_date 断言失败）

- [ ] **Step 3: 实现**

`src/mqt/backtest/engine.py`：

(a) `BacktestOut` 字段列表 `benchmark_name: str | None` 之后加：

```python
    execution_constraints: bool = False
```

(b) 模块导入区追加：

```python
from mqt.backtest.executable import defer_signals, lot_share_counts
from mqt.research.tradable import exec_day_flags, limit_up_threshold
```

(c) `TRADING_DAYS = 252` 之后加辅助函数：

```python
def _apply_execution_constraints(
    df_idx: pd.DataFrame,
    symbol: str,
    entries: pd.Series,
    exits: pd.Series,
) -> tuple[pd.Series, pd.Series]:
    """执行日约束：涨跌停/停牌不可成交的信号顺延（最多 3 天）。

    港股（limit_up_threshold 为 None）与缺 symbol 的帧跳过。can_buy/can_sell
    按执行日（信号所在 bar，即原信号日的下一根）开盘价相对前收判定。
    """
    if not symbol or limit_up_threshold(symbol) is None:
        return entries, exits
    open_ = df_idx["open"].astype(float)
    prev_close = df_idx["close"].astype(float).shift(1)
    volume = df_idx["volume"].astype(float) if "volume" in df_idx.columns else None
    can_buy: list[bool] = []
    can_sell: list[bool] = []
    for i, ts in enumerate(df_idx.index):
        vol = volume.iloc[i] if volume is not None else None
        b, s = exec_day_flags(
            symbol,
            open_=open_.iloc[i],
            prev_close=prev_close.iloc[i],
            volume=vol,
            date=ts,
        )
        can_buy.append(b)
        can_sell.append(s)
    return defer_signals(
        entries,
        exits,
        pd.Series(can_buy, index=df_idx.index),
        pd.Series(can_sell, index=df_idx.index),
    )
```

(d) `_run_common` 签名加关键字参数 `execution_constraints: bool = True`；把 `pf = vbt.Portfolio.from_signals(...)` 起至 `equity = equity.rename("equity")` 止的重构为内部闭包 `_build_pf(entries, exits, size)`，并在 `shift(1)` 后插入约束与两遍收敛：

```python
    symbol = str(df["symbol"].iloc[0]) if "symbol" in df.columns else ""
    lots_active = execution_constraints and bool(symbol) and limit_up_threshold(symbol) is not None
    if execution_constraints:
        entries, exits = _apply_execution_constraints(df_idx, symbol, entries, exits)

    def _build_pf(
        e: pd.Series, x: pd.Series, size: np.ndarray | None = None
    ) -> vbt.Portfolio:
        kwargs: dict[str, Any] = {}
        if size is not None:
            kwargs["size"] = size
            kwargs["size_type"] = "shares"
        return vbt.Portfolio.from_signals(
            close,
            entries=e,
            exits=x,
            price=df_idx["open"].astype(float),
            fees=fee,
            slippage=slippage,
            freq="D",
            init_cash=init_cash,
            **kwargs,
        )

    pf = _build_pf(entries, exits)
    equity = pf.value()
    if not isinstance(equity, pd.Series):
        equity = equity.iloc[:, 0]
    equity = equity.rename("equity")

    if lots_active:
        shares = lot_share_counts(equity, df_idx["open"].astype(float))
        entries = entries & (shares > 0)  # 买不起一手的信号作废
        if bool(entries.any()):
            pf = _build_pf(entries, exits, size=shares.to_numpy(dtype=float))
            equity = pf.value()
            if not isinstance(equity, pd.Series):
                equity = equity.iloc[:, 0]
            equity = equity.rename("equity")
```

(e) `_run_common` 的 `BacktestOut(...)` 构造加 `execution_constraints=execution_constraints`；`run_backtest_with_signals` / `run_backtest_on_df` 签名加 `execution_constraints: bool = True` 并透传。

- [ ] **Step 4: 跑测试确认通过 + 全量回归**

Run: `uv run pytest tests/backtest/ -q && uv run pytest tests/ -q`
Expected: 全绿。若 `tests/strategies/` 或 `tests/api/` 有依赖碎股成交/小资金的断言，逐一核对并按同一口径修（整手是刻意行为变更，在提交信息中说明）。

- [ ] **Step 5: Commit**

```bash
git add src/mqt/backtest/engine.py tests/backtest/test_engine.py tests/backtest/test_executable.py
git commit -m "feat: 单标的回测接入执行约束（涨跌停顺延/停牌/整手两遍收敛），默认开启"
```

---

### Task 4: runner + API 透传与契约同步

**Files:**
- Modify: `src/mqt/backtest/runner.py`（`run_backtest` 加参数透传，params 落库）
- Modify: `src/mqt/api/routes/backtests.py`（`BacktestRequest` 加字段、`_serialize` 输出）
- Modify: `web/openapi.json`、`web/src/api-types.ts`（重新生成，CI 有漂移检查）

**Interfaces:**
- Consumes: Task 3 的 `run_backtest_on_df/run_backtest_with_signals(..., execution_constraints=)` 与 `BacktestOut.execution_constraints`
- Produces: `POST /api/v1/backtests/run` 请求体新增 `execution_constraints: bool = true`；响应新增同名字段。

- [ ] **Step 1: 修改 runner**

`src/mqt/backtest/runner.py` `run_backtest` 签名加 `execution_constraints: bool = True`，传入 `_bars_to_df` 后的 `run_backtest_on_df(..., execution_constraints=execution_constraints)`（ML 分支 `_run_ml_backtest` 若调 `run_backtest_with_signals`，同样透传）；`save_run` 前把口径写入参数快照：`params = {**(params or {}), "execution_constraints": execution_constraints}`。

- [ ] **Step 2: 修改 API 路由**

`src/mqt/api/routes/backtests.py`：

```python
class BacktestRequest(BaseModel):
    ...
    save: bool = True
    execution_constraints: bool = True
```

`_run_and_save` 中 `run_backtest(..., execution_constraints=req.execution_constraints)`；`_serialize` 的 payload 加 `"execution_constraints": out.execution_constraints`。

- [ ] **Step 3: 回归 + 契约重新生成**

Run: `uv run pytest tests/ -q`
Expected: 全绿。

Run:
```bash
uv run python scripts/export_openapi.py
npm --prefix web run gen:api
npm --prefix web run build
```
Expected: openapi.json / api-types.ts 更新，`build` 成功。

- [ ] **Step 4: Commit**

```bash
git add src/mqt/backtest/runner.py src/mqt/api/routes/backtests.py web/openapi.json web/src/api-types.ts
git commit -m "feat: 回测 API 透传 execution_constraints 并同步契约"
```

---

### Task 5: `panel_builder` 携带执行日可成交标志（缓存 v8→v9）

**Files:**
- Modify: `src/mqt/research/panel_builder.py`（`PanelRow`、`_compute_panel`、宽表组装处）
- Modify: `src/mqt/research/panel_cache.py:35`（`_PANEL_VERSION = "v8"` → `"v9"`）
- Test: `tests/research/test_panel_builder_fundamental.py` 或新建 `tests/research/test_panel_exec_flags.py`

**Interfaces:**
- Consumes: Task 1 `exec_day_flags`
- Produces: 宽表新增列 `exec_buy_ok` / `exec_sell_ok`（bool，可空）；`PanelRow` 新增
  `exec_buy_ok: list[bool] | None = None`、`exec_sell_ok: list[bool] | None = None`。Task 6 依赖列名 `exec_buy_ok`/`exec_sell_ok`。

- [ ] **Step 1: 写失败测试**

新建 `tests/research/test_panel_exec_flags.py`：

```python
"""面板执行日可成交标志测试。"""

from __future__ import annotations

import pandas as pd

from mqt.research.panel_builder import PanelRow, _compute_panel


def _frame(closes: list[float], opens: list[float]) -> pd.DataFrame:
    n = len(closes)
    idx = pd.bdate_range("2024-01-01", periods=n)
    return pd.DataFrame(
        {
            "open": opens,
            "high": [max(o, c) for o, c in zip(opens, closes)],
            "low": [min(o, c) for o, c in zip(opens, closes)],
            "close": closes,
            "volume": [1e6] * n,
        },
        index=idx,
    )


def test_compute_panel_carries_exec_flags() -> None:
    # 月末截面后一根开盘 +10%（执行日涨停 → 不可买）
    closes = [10.0] * 21 + [11.0, 11.0]
    opens = [10.0] * 22 + [12.1, 12.1]
    row = _compute_panel("600000", _frame(closes, opens), horizon=1)
    assert row is not None
    assert row.exec_buy_ok is not None and row.exec_sell_ok is not None
    assert row.exec_buy_ok[-1] is False  # 执行日开盘涨停
    assert row.exec_sell_ok[-1] is True


def test_compute_panel_exec_flags_tradable_day() -> None:
    closes = [10.0] * 21 + [10.5, 10.5]
    opens = [10.0] * 22 + [10.5, 10.5]
    row = _compute_panel("600000", _frame(closes, opens), horizon=1)
    assert row is not None
    assert row.exec_buy_ok[-1] is True
```

注意 `_compute_panel` 的 `MIN_HISTORY_BARS` 与月末截面逻辑：入参帧需足够长（≥ MIN_HISTORY_BARS，见 `panel_builder.py:92,110`），上面的 23 根如不足则按 `MIN_HISTORY_BARS` 补长（写成 helper 内参数化）。

- [ ] **Step 2: 跑测试确认失败**

Run: `uv run pytest tests/research/test_panel_exec_flags.py -q`
Expected: FAIL（`AttributeError: 'PanelRow' object has no attribute 'exec_buy_ok'`）

- [ ] **Step 3: 实现**

`src/mqt/research/panel_builder.py`：

(a) `PanelRow` 在 `label_ends` 后加：

```python
    exec_buy_ok: list[bool] | None = None
    exec_sell_ok: list[bool] | None = None
```

(b) `_compute_panel` 里 `section_ts` 过滤完成之后、`forward` 循环之前，计算执行日标志（执行日 = 截面日下一根 bar，开盘相对截面收盘）：

```python
    from mqt.research.tradable import exec_day_flags

    idx_all = close.index
    exec_buy_ok: list[bool] = []
    exec_sell_ok: list[bool] = []
    for ts in section_ts:
        pos = int(idx_all.get_loc(ts))
        nxt = pos + 1
        if nxt >= len(idx_all):
            exec_buy_ok.append(False)
            exec_sell_ok.append(False)
            continue
        nts = idx_all[nxt]
        vol = df["volume"].loc[nts] if "volume" in df.columns else None
        op = df["open"].loc[nts] if "open" in df.columns else None
        b, s = exec_day_flags(
            symbol, open_=op, prev_close=close.loc[ts], volume=vol, date=nts
        )
        exec_buy_ok.append(b)
        exec_sell_ok.append(s)
```

(c) `PanelRow` 构造处（`_compute_panel` 返回处，参照现有 `label_ends=label_ends`）加 `exec_buy_ok=exec_buy_ok, exec_sell_ok=exec_sell_ok`。

(d) 宽表组装处（`panel_builder.py` 约 369-390 行，`"fwd_ret": row.forward_returns` 附近）在有标志时追加列：

```python
        "exec_buy_ok": row.exec_buy_ok,
        "exec_sell_ok": row.exec_sell_ok,
```

与 `label_ends` 同样的「可空列」处理模式（找到现有 `label_ends` 列的组装代码照抄）。

(e) `src/mqt/research/panel_cache.py:35` `_PANEL_VERSION = "v8"` → `"v9"`（旧缓存指纹自然 miss 重算，README 有同类先例）。

- [ ] **Step 4: 跑测试 + 全量回归**

Run: `uv run pytest tests/research/test_panel_exec_flags.py tests/research/test_panel_builder_fundamental.py tests/research/test_panel_cache.py tests/research/test_panel_freq.py -q && uv run pytest tests/ -q`
Expected: 全绿。

- [ ] **Step 5: Commit**

```bash
git add src/mqt/research/panel_builder.py src/mqt/research/panel_cache.py tests/research/test_panel_exec_flags.py
git commit -m "feat: 截面面板携带执行日可成交标志（缓存 v9）"
```

---

### Task 6: `factor_combo.monthly_rebalance` 接入执行约束

**Files:**
- Modify: `src/mqt/research/factor_combo.py`（`monthly_rebalance`）
- Test: `tests/research/test_factor_combo.py`（追加）

**Interfaces:**
- Consumes: Task 5 的 `exec_buy_ok` / `exec_sell_ok` 列
- Produces: `monthly_rebalance(..., execution_constraints: bool = True)`；月度明细行新增 `blocked_buy` / `blocked_sell`（list[str]，可为空列表）。 regimes/timing 等编排方（`run_combo`、`regime_combo`）经 `monthly_rebalance` 自动继承，无需改签名。

- [ ] **Step 1: 写失败测试**

`tests/research/test_factor_combo.py` 末尾追加（构造最小面板：4 期 × 6 只，score 用 `mom` 列，fwd_ret 给定）：

```python
def _panel_with_exec_flags(blocked: dict[tuple[str, str], bool]) -> pd.DataFrame:
    """4 期 × 6 只合成面板；blocked[(date, symbol)]=True 表示执行日不可买。"""
    rows = []
    symbols = [f"60{i:04d}" for i in range(6)]
    for t in range(4):
        date = f"2024-0{t+1}-28"
        for i, sym in enumerate(symbols):
            rows.append(
                {
                    "date": date,
                    "symbol": sym,
                    "mom": float(6 - i),  # 排名固定：60i 名次 = i
                    "fwd_ret": 0.01 * (i + 1),
                    "exec_buy_ok": not blocked.get((date, sym), False),
                    "exec_sell_ok": True,
                }
            )
    return pd.DataFrame(rows)


def test_combo_defers_blocked_buy_to_cash() -> None:
    from mqt.research.factor_combo import monthly_rebalance

    panel = _panel_with_exec_flags({("2024-02-28", "600000"): True})  # 最优票 2 月不可买
    out = monthly_rebalance(panel, ["mom"], {"mom": 1.0}, top_k=3)
    feb = next(r for r in out["monthly"] if r["date"].startswith("2024-02"))
    assert "600000" in feb["blocked_buy"]
    assert "600000" not in feb["top"]
    # 被挡票留现金：本期收益 = 可买两票的均值
    assert feb["combo"] != pytest.approx(
        (0.01 + 0.02 + 0.03) / 3 - feb["cost"], abs=1e-9
    )


def test_combo_keeps_position_when_sell_blocked() -> None:
    from mqt.research.factor_combo import monthly_rebalance

    # 第 1 期持仓含 600005；第 2 期它跌出 top3 且执行日跌停卖不出 → 保留
    panel = _panel_with_exec_flags({})
    panel.loc[
        (panel["date"] == "2024-02-28") & (panel["symbol"] == "600005"), "exec_sell_ok"
    ] = False
    panel.loc[
        (panel["date"] == "2024-02-28") & (panel["symbol"] == "600005"), "mom"
    ] = -1.0  # 跌出选股
    out = monthly_rebalance(panel, ["mom"], {"mom": 1.0}, top_k=3)
    feb = next(r for r in out["monthly"] if r["date"].startswith("2024-02"))
    assert "600005" in feb["blocked_sell"]
    # 保留仓的收益计入本期（fwd_ret=0.06）
    assert feb["combo"] == pytest.approx((0.01 + 0.02 + 0.03 + 0.06) / 4 - feb["cost"])
```

- [ ] **Step 2: 跑测试确认失败**

Run: `uv run pytest tests/research/test_factor_combo.py -q`
Expected: 2 个新用例 FAIL（无 `blocked_buy`/`blocked_sell` 字段或行为未实现）。

- [ ] **Step 3: 实现**

`src/mqt/research/factor_combo.py` `monthly_rebalance`：

(a) 签名加 `execution_constraints: bool = True`（放在 `max_adv_pct` 后）。

(b) 循环内 `picked = ...` 之后、`held = ...` 之前插入：

```python
        blocked_buy: list[str] = []
        blocked_sell: list[str] = []
        use_exec = execution_constraints and "exec_buy_ok" in picked.columns
        if use_exec:
            buy_ok = picked["exec_buy_ok"].fillna(False).astype(bool).to_numpy()
            blocked_buy = [str(s) for s in picked.loc[~buy_ok, "symbol"]]
            picked = picked[buy_ok]
            if len(picked) < max(3, top_k // 2):
                skipped += 1
                continue
            # 卖出侧：上期持仓中本期未入选且执行日跌停卖不出的，保留旧仓
            if prev_held:
                sell_rows = group[group["symbol"].isin(prev_held - set(picked["symbol"]))]
                if len(sell_rows) and "exec_sell_ok" in sell_rows.columns:
                    sell_ok = sell_rows["exec_sell_ok"].fillna(False).astype(bool)
                    blocked_sell = [str(s) for s in sell_rows.loc[~sell_ok, "symbol"]]
```

(c) `held` 计算改为：

```python
        held = set(picked["symbol"].tolist()) | set(blocked_sell)
```

(d) `combo` 收益改为对 held 求均值（保留仓从 group 取 fwd_ret）：

```python
        if blocked_sell:
            extra = group.loc[
                group["symbol"].isin(blocked_sell), "fwd_ret"
            ].dropna()
            combo = float(pd.concat([picked["fwd_ret"], extra]).mean())
        else:
            combo = float(picked["fwd_ret"].mean())
```

(e) 换手按实际保留集计算：`overlap = len((prev_held - set(blocked_sell_prev)) & held)`——实现上把上一期的 `blocked_sell` 记为循环外变量 `prev_blocked_sell: set[str] = set()`，每期 `overlap = len((prev_held - prev_blocked_sell) & held)`，`turnover = 1.0 - overlap / max(len(prev_held) - len(prev_blocked_sell), 1) if prev_held else 1.0`，循环末尾 `prev_blocked_sell = set(blocked_sell)`。

(f) row 字典加：

```python
        if blocked_buy:
            row["blocked_buy"] = blocked_buy
        if blocked_sell:
            row["blocked_sell"] = blocked_sell
```

- [ ] **Step 4: 跑测试 + 全量回归**

Run: `uv run pytest tests/research/test_factor_combo.py tests/research/test_regime_combo.py tests/research/test_factor_timing.py -q && uv run pytest tests/ -q`
Expected: 全绿。若 regime/timing 既有断言因换手口径微变而失败，核对是否属于「成本只计实际成交」的合理变化并在提交信息注明。

- [ ] **Step 5: Commit**

```bash
git add src/mqt/research/factor_combo.py tests/research/test_factor_combo.py
git commit -m "feat: 组合链调仓接入执行约束（涨停顺延/跌停保留旧仓）"
```

---

### Task 7: 数据管道 change_pct 覆盖检查（doctor）

**Files:**
- Modify: `src/mqt/data/doctor.py`（新增检查项）
- Test: `tests/data/test_doctor_backup.py`（追加；若该文件与 doctor 命令耦合度低则新建 `tests/data/test_doctor_checks.py`）

**Interfaces:**
- Consumes: `Bar.change_pct` 列（已存在，无需迁移）
- Produces: doctor 报告新增 `change_pct` 段：`{"symbols_with_pct": int, "symbols_total": int, "rows_with_pct": int, "rows_total": int}`。

- [ ] **Step 1: 先探明事实（决定实现内容）**

Run: `uv run python - <<'EOF'
import akshare as ak
df = ak.stock_zh_a_daily(symbol="sh600519", adjust="qfq")
print(list(df.columns))
EOF`
（联网命令；若当前环境无网络则跳过本步，按「sina 无涨跌幅列」实现——`panel_builder.py:95` 注释与库内 1190 万行全 NULL 已是充分证据。）

Expected: 列名列表中无「涨跌幅」（sina 源），确认 `_normalize_rows` 维持现状（东财降级分支已映射，`warehouse.py:31,98,224` 已具备落库能力）。

- [ ] **Step 2: 写失败测试**

```python
def test_doctor_change_pct_coverage(tmp_path):
    from datetime import date

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from mqt.data.doctor import change_pct_coverage
    from mqt.db.models import Bar, Base

    eng = create_engine(f"sqlite:///{tmp_path/'d.db'}")
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng)()
    db.add(Bar(symbol="600000", date=date(2024, 1, 2), open=1, high=1, low=1,
               close=1, volume=1, change_pct=2.5, adjust="qfq"))
    db.add(Bar(symbol="600000", date=date(2024, 1, 3), open=1, high=1, low=1,
               close=1, volume=1, change_pct=None, adjust="qfq"))
    db.add(Bar(symbol="000001", date=date(2024, 1, 2), open=1, high=1, low=1,
               close=1, volume=1, change_pct=None, adjust="qfq"))
    db.commit()
    cov = change_pct_coverage(db)
    assert cov == {"symbols_with_pct": 1, "symbols_total": 2,
                   "rows_with_pct": 1, "rows_total": 3}
```

（若 doctor 的检查函数带固定返回结构，按同文件既有检查函数的实际签名调整；先读 `src/mqt/data/doctor.py` 确定返回约定。）

- [ ] **Step 3: 实现**

`src/mqt/data/doctor.py` 加：

```python
def change_pct_coverage(db: Session) -> dict[str, int]:
    """bars.change_pct 覆盖率：真值仅经东财降级路径落库（sina 主源无此列）。"""
    rows_total = db.scalar(select(func.count()).select_from(Bar)) or 0
    rows_with_pct = db.scalar(
        select(func.count()).select_from(Bar).where(Bar.change_pct.is_not(None))
    ) or 0
    symbols_total = db.scalar(select(func.count(func.distinct(Bar.symbol)))) or 0
    symbols_with_pct = db.scalar(
        select(func.count(func.distinct(Bar.symbol))).where(Bar.change_pct.is_not(None))
    ) or 0
    return {
        "symbols_with_pct": int(symbols_with_pct),
        "symbols_total": int(symbols_total),
        "rows_with_pct": int(rows_with_pct),
        "rows_total": int(rows_total),
    }
```

并接入 doctor 汇总输出（找到 `doctor` 命令组装报告的函数，把该段并入；参照同文件既有检查项的接入方式）。

- [ ] **Step 4: 跑测试 + 全量回归 + Commit**

```bash
uv run pytest tests/data/ -q && uv run pytest tests/ -q && uv run ruff check src/ tests/
git add src/mqt/data/doctor.py tests/data/
git commit -m "feat: doctor 增加 change_pct 覆盖率检查"
```

---

### Task 8: README 口径更新

**Files:**
- Modify: `README.md`

- [ ] **Step 1: 修改两处**

(a) `README.md:169` 附近「策略与 ML 信号按收盘后可知处理，统一下一根日线开盘成交；仍是日线向量化回测，未完整模拟涨跌停、停牌与整手约束。」改为：

```
- 策略与 ML 信号按收盘后可知处理，统一下一根日线开盘成交。执行约束默认开启：涨跌停
  （板块阈值随制度日期变化，开盘触板即不可成交）与停牌的信号顺延至下一可成交日（最多 3
  天，过期丢弃），买入按 100 股整手取整（资金不足的信号作废）。判定基于 qfq 价格推导
  （库内 change_pct 恒 NULL，仅东财降级路径积累真值）；qfq 在除息日失真，可能偶发误判。
```

(b) 「收益口径纪律」第 5 条之后加第 6 条：

```
6. 任何回测/组合结论必须声明是否含执行约束（`execution_constraints`，默认开）与数据窗口；
   关闭约束的结果与历史 `BacktestRun` 可比，开启约束后为可比口径。
```

- [ ] **Step 2: Commit**

```bash
git add README.md
git commit -m "docs: README 执行约束口径与收益口径纪律更新"
```

---

### Task 9: 真实样本验证

**Files:**
- Create: `docs/execution-constraints-validation.md`

- [ ] **Step 1: 对比实验**

用本地 `mqt.db` 选一只 2015 年高波动股（如 `601988` 或 `600000` 任一含 2015 年数据的标的），分别用 `execution_constraints=True/False` 跑同一内置策略（`uv run python` 直调 `mqt.backtest.runner.run_backtest`，构造内存 Session 指向 `mqt.db`），记录：交易次数、最终权益、年化、最大回撤的差异。

- [ ] **Step 2: 写验收文档**

`docs/execution-constraints-validation.md` 记录：实验标的/窗口/策略、开/关两组指标对比表、差异归因（顺延丢失的交易、整手现金拖累）、结论（约束方向是否符合预期：开启后收益应不高于关闭）。若发现异常（开启后收益反而显著更高），先排查实现再下结论。

- [ ] **Step 3: Commit**

```bash
git add docs/execution-constraints-validation.md
git commit -m "docs: 执行约束真实样本验证记录"
```

---

## Self-Review 记录

- 规格覆盖：三条已确认决策（qfq 阈值+管道、顺延 3 天、双链接入）→ Task 1/7、Task 2/3/6、Task 3-6；默认开启+flag 记录 → Task 3/4；README 口径 → Task 8；验收 → Task 9。设计文档中的「9.8/19.8 缓冲」按 Global Constraints 改为复用既有精确阈值惯例，其余一致。
- 类型一致性：`exec_day_flags` 返回 `tuple[bool, bool]`（Task 1=2/3/5 用法一致）；面板列名 `exec_buy_ok`/`exec_sell_ok`（Task 5=6 一致）；`execution_constraints` 参数名贯穿 Task 3/4/6。
- 已知回归风险：`tests/backtest/test_engine.py::test_entry_exit_timing`（Task 3 Step 1 已给修法）；regime/timing 换手口径（Task 6 Step 4 给了处置原则）。

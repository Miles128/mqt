from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import JSON, Date, DateTime, Float, LargeBinary, String, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class CacheBase(DeclarativeBase):
    """研究缓存独立库（mqt-cache.db）的声明基类，不进主库迁移。"""


class SchemaMeta(Base):
    """显式 schema 版本：替代“只看 create_all 是否成功”的隐式判断。"""

    __tablename__ = "schema_meta"

    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class WarehouseRevision(Base):
    """数据修订令牌，与行情写入同事务提交。"""

    __tablename__ = "warehouse_revisions"
    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    token: Mapped[str] = mapped_column(String(32))


class Bar(Base):
    """日线 OHLCV 仓库（前复权为主）。与 StockResearch 的 DailyBar 同构，独立库。"""

    __tablename__ = "bars"

    symbol: Mapped[str] = mapped_column(String(12), primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    open: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    volume: Mapped[float] = mapped_column(Float)
    amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    change_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    adjust: Mapped[str] = mapped_column(String(8), default="qfq")
    source: Mapped[str] = mapped_column(String(32), default="akshare")

    def to_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "date": self.date.isoformat(),
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
            "amount": self.amount,
            "change_pct": self.change_pct,
            "adjust": self.adjust,
            "source": self.source,
        }


class BacktestRun(Base):
    """回测运行记录（策略快照 + 配置 + 绩效指标）。"""

    __tablename__ = "backtest_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(12))
    kind: Mapped[str] = mapped_column(String(32))
    strategy_name: Mapped[str] = mapped_column(String(64))
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    start: Mapped[date | None] = mapped_column(Date, nullable=True)
    end: Mapped[date | None] = mapped_column(Date, nullable=True)
    fee: Mapped[float] = mapped_column(Float, default=0.0003)
    slippage: Mapped[float] = mapped_column(Float, default=0.0)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "symbol": self.symbol,
            "kind": self.kind,
            "strategy_name": self.strategy_name,
            "params": self.params,
            "start": self.start.isoformat() if self.start else None,
            "end": self.end.isoformat() if self.end else None,
            "fee": self.fee,
            "slippage": self.slippage,
            "metrics": self.metrics,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Factor(Base):
    """自定义因子：表达式 + 元数据。内置因子在代码中定义，不入库。"""

    __tablename__ = "factors"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(64))
    expression: Mapped[str] = mapped_column(String(1024))
    description: Mapped[str] = mapped_column(String(512), default="")
    params: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "key": self.key,
            "name": self.name,
            "expression": self.expression,
            "description": self.description,
            "params": self.params,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class SavedStrategy(Base):
    """自定义规则策略：entry/exit 表达式 + 元数据。"""

    __tablename__ = "saved_strategies"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    entry_expr: Mapped[str] = mapped_column(String(1024))
    exit_expr: Mapped[str] = mapped_column(String(1024))
    description: Mapped[str] = mapped_column(String(512), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "entry_expr": self.entry_expr,
            "exit_expr": self.exit_expr,
            "description": self.description,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }

    def params(self) -> dict[str, str]:
        return {"entry_expr": self.entry_expr, "exit_expr": self.exit_expr}


class MlModel(Base):
    """ML 模型：walk-forward 训练记录 + 评估指标 + 预测序列（无前视）。"""

    __tablename__ = "ml_models"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    symbol: Mapped[str] = mapped_column(String(12))
    horizon: Mapped[int] = mapped_column(default=5)
    features: Mapped[list] = mapped_column(JSON, default=list)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "symbol": self.symbol,
            "horizon": self.horizon,
            "features": self.features,
            "metrics": self.metrics,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class MlPrediction(Base):
    """ML 逐日预测（walk-forward 产出，可直接作信号，无前视）。"""

    __tablename__ = "ml_predictions"

    id: Mapped[int] = mapped_column(primary_key=True)
    model_id: Mapped[int] = mapped_column(index=True)
    symbol: Mapped[str] = mapped_column(String(12))
    date: Mapped[date] = mapped_column(Date)
    pred: Mapped[float] = mapped_column(Float)


class ValuationBar(Base):
    """日频估值（akshare stock_a_indicator_lg）：PE/PB/PS/股息率/市值。"""

    __tablename__ = "valuation_bars"

    symbol: Mapped[str] = mapped_column(String(12), primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    pe: Mapped[float | None] = mapped_column(Float, nullable=True)
    pe_ttm: Mapped[float | None] = mapped_column(Float, nullable=True)
    pb: Mapped[float | None] = mapped_column(Float, nullable=True)
    ps: Mapped[float | None] = mapped_column(Float, nullable=True)
    ps_ttm: Mapped[float | None] = mapped_column(Float, nullable=True)
    dv_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    dv_ttm: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_mv: Mapped[float | None] = mapped_column(Float, nullable=True)
    circ_mv: Mapped[float | None] = mapped_column(Float, nullable=True)

    def to_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "date": self.date.isoformat(),
            "pe": self.pe,
            "pe_ttm": self.pe_ttm,
            "pb": self.pb,
            "ps_ttm": self.ps_ttm,
            "dv_ratio": self.dv_ratio,
            "total_mv": self.total_mv,
            "circ_mv": self.circ_mv,
        }


class Financial(Base):
    """季频财务指标（新浪财务分析，announce_date 防前视对齐）。"""

    __tablename__ = "financials"

    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(12), index=True)
    report_date: Mapped[date] = mapped_column(Date)
    announce_date: Mapped[date] = mapped_column(Date)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)


class BoardBar(Base):
    """行业板块日线（东财行业板块，symbol 为板块中文名）。"""

    __tablename__ = "board_bars"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    open: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    volume: Mapped[float] = mapped_column(Float)
    amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(32), default="akshare")

    def to_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "date": self.date.isoformat(),
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
            "amount": self.amount,
        }


class UniverseStock(Base):
    """全市场股票池（akshare 全市场快照）：代码 + 名称。"""

    __tablename__ = "universe"

    symbol: Mapped[str] = mapped_column(String(12), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    market: Mapped[str] = mapped_column(String(8), default="A")
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | delisted
    added_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    last_bar_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    def to_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "name": self.name,
            "market": self.market,
            "status": self.status,
            "last_bar_date": self.last_bar_date.isoformat() if self.last_bar_date else None,
        }


class IndexConstituent(Base):
    """指数成分股快照：按 index_code + as_of + symbol 保存，用于逐步积累历史池。"""

    __tablename__ = "index_constituents"

    index_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    as_of: Mapped[date] = mapped_column(Date, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(12), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    weight: Mapped[float | None] = mapped_column(Float, nullable=True)

    def to_dict(self) -> dict[str, object]:
        return {
            "index_code": self.index_code,
            "as_of": self.as_of.isoformat(),
            "symbol": self.symbol,
            "name": self.name,
            "weight": self.weight,
        }


class FactorPanelCache(CacheBase):
    """截面因子面板缓存：每 (参数指纹, symbol) 一行。

    存在独立缓存库 mqt-cache.db（见 mqt.db.cache）：可按指纹整体淘汰、
    可整库删除重建；values/forward 存 float64 BLOB（月末 × 因子 矩阵），
    命中时免重算；过期判定：universe.last_bar_date 晚于缓存时记录的
    max_bar_date（数据仓库更新后自动增量重算该 symbol）。
    """

    __tablename__ = "factor_panel_cache"

    params_fp: Mapped[str] = mapped_column(String(32), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(12), primary_key=True)
    start: Mapped[str] = mapped_column(String(16), default="")
    horizon: Mapped[int] = mapped_column(default=20)
    factor_keys_json: Mapped[str] = mapped_column(String(8192), default="[]")
    dates_json: Mapped[str] = mapped_column(String(8192), default="[]")
    values_blob: Mapped[bytes] = mapped_column(default=b"")
    forward_blob: Mapped[bytes] = mapped_column(default=b"")
    max_bar_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class MarketTask(Base):
    """全市场下载后台任务进度（单行）。"""

    __tablename__ = "market_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), default="bars")
    total: Mapped[int] = mapped_column(default=0)
    done: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(16), default="running")  # running|done|failed|cancelled
    message: Mapped[str] = mapped_column(String(512), default="")
    started_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "kind": self.kind,
            "total": self.total,
            "done": self.done,
            "status": self.status,
            "message": self.message,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
        }


class LhbDetail(Base):
    """龙虎榜每日明细（东财）：上榜股票买卖金额与营业部席位。"""

    __tablename__ = "lhb_details"

    id: Mapped[int] = mapped_column(primary_key=True)
    date: Mapped[date] = mapped_column(Date, index=True)
    symbol: Mapped[str] = mapped_column(String(12), index=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    reason: Mapped[str] = mapped_column(String(128), default="")  # 上榜原因
    close: Mapped[float | None] = mapped_column(Float, nullable=True)
    change_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    turnover_rate: Mapped[float | None] = mapped_column(Float, nullable=True)  # 换手率
    net_buy: Mapped[float | None] = mapped_column(Float, nullable=True)  # 龙虎榜净买额（元）

    def to_dict(self) -> dict[str, object]:
        return {
            "date": self.date.isoformat(),
            "symbol": self.symbol,
            "name": self.name,
            "reason": self.reason,
            "close": self.close,
            "change_pct": self.change_pct,
            "turnover_rate": self.turnover_rate,
            "net_buy": self.net_buy,
        }


class LearnedFactor(Base):
    """截面 ML / LSTM 等学习因子：元数据 + 权重 BLOB。

    得分在 learned_factor_values；同 key 覆盖写入。
    """

    __tablename__ = "learned_factors"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(32))  # cross_ml | deep_lstm
    features: Mapped[list] = mapped_column(JSON, default=list)
    hyperparams: Mapped[dict] = mapped_column(JSON, default=dict)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    weights_blob: Mapped[bytes] = mapped_column(LargeBinary, default=b"")
    weights_format: Mapped[str] = mapped_column(String(16), default="sklearn")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "key": self.key,
            "name": self.name,
            "kind": self.kind,
            "features": self.features,
            "hyperparams": self.hyperparams,
            "metrics": self.metrics,
            "weights_format": self.weights_format,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class LearnedFactorValue(Base):
    """学习因子截面得分（symbol × 月末日期）。"""

    __tablename__ = "learned_factor_values"

    factor_id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(12), primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    value: Mapped[float] = mapped_column(Float)


class PaperAccount(Base):
    """本地模拟盘账户（单用户默认一条）。"""

    __tablename__ = "paper_accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), default="默认")
    cash: Mapped[float] = mapped_column(Float, default=100_000.0)
    init_cash: Mapped[float] = mapped_column(Float, default=100_000.0)
    max_weight: Mapped[float] = mapped_column(Float, default=0.2)
    stop_loss: Mapped[float] = mapped_column(Float, default=-0.15)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "cash": self.cash,
            "init_cash": self.init_cash,
            "max_weight": self.max_weight,
            "stop_loss": self.stop_loss,
        }


class PaperPosition(Base):
    __tablename__ = "paper_positions"

    account_id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(12), primary_key=True)
    shares: Mapped[float] = mapped_column(Float)
    cost: Mapped[float] = mapped_column(Float)


class PaperFill(Base):
    __tablename__ = "paper_fills"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(index=True)
    symbol: Mapped[str] = mapped_column(String(12))
    side: Mapped[str] = mapped_column(String(8))
    shares: Mapped[float] = mapped_column(Float)
    price: Mapped[float] = mapped_column(Float)
    date: Mapped[date] = mapped_column(Date)
    note: Mapped[str] = mapped_column(String(128), default="")


class PaperEquity(Base):
    __tablename__ = "paper_equity"

    account_id: Mapped[int] = mapped_column(primary_key=True)
    date: Mapped[date] = mapped_column(Date, primary_key=True)
    equity: Mapped[float] = mapped_column(Float)
    cash: Mapped[float] = mapped_column(Float)


class MiningTask(Base):
    """挖掘后台任务（截面 IC / 截面 ML）：状态 + 结果 JSON。

    长计算（全市场首算 ~分钟级）不阻塞 API 线程池：
    提交 → 有界线程池计算 → 前端通过 SSE（/research/task/{id}/events）取进度与结果。
    """

    __tablename__ = "mining_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), default="cross_ic")  # cross_ic|cross_ml
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|running|done|failed|cancelled
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    message: Mapped[str] = mapped_column(String(512), default="")
    started_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "kind": self.kind,
            "status": self.status,
            "result": self.result,
            "message": self.message,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
        }

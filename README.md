# MQT (QuantTrade)

专业方向的本地 A 股量化投资工作台。数据源直接走 akshare（新浪主 / 东财备），量化栈全部使用成熟工具：vectorbt / quantstats / empyrical / PyPortfolioOpt。

PRD 见 `.prd/PRD.md`。

## 参考与引用的项目

| 类别 | 项目 | 本项目中的用途 / 引用方式 |
| --- | --- | --- |
| 同作者项目 | [StockResearch](https://github.com/Miles128/StockResearch) | 前作 AI 投研终端；参考其数据源三级降级思路、`DailyBar` 模型与 Web 三栏壳，现数据源直接走 akshare |
| 同作者项目 | Metron（格衡） | 本地模型选择工作台；通过子进程 + CSV/YAML/JSON 桥接做模型选择、特征准入与闭环验证（`src/mqt/research/metron_bridge.py`、`metron_closed_loop.py`、`expr_to_metron.py`） |
| 因子定义 | [Microsoft Qlib](https://github.com/microsoft/qlib) | 移植 Alpha158 因子表达式定义与算子口径，不引入 Qlib 框架（`src/mqt/expressions/alpha158.py`） |
| 数据 | [akshare](https://github.com/akfamily/akshare) | A 股/港股行情、估值、财务、行业板块、龙虎榜、指数成分股数据源（新浪主、东财备） |
| 回测与组合 | [vectorbt](https://github.com/polakowo/vectorbt) · [quantstats](https://github.com/ranaroussi/quantstats) · [empyrical-reloaded](https://github.com/stefan-jansen/empyrical-reloaded) · [PyPortfolioOpt](https://github.com/robertmartin8/PyPortfolioOpt) | 向量化回测、绩效指标、最大夏普 / 有效前沿组合优化 |
| 因子与研究 | [pandas-ta](https://github.com/twopirllc/pandas-ta) · [asteval](https://github.com/newville/asteval) · [scikit-learn](https://github.com/scikit-learn/scikit-learn) · [PyTorch](https://github.com/pytorch/pytorch) · [DuckDB](https://github.com/duckdb/duckdb) | 技术指标、表达式安全求值、截面 ML（HistGB / Lasso / RF）、轻量 MLP/LSTM、SQLite 列式扫描与 Parquet 导出 |
| 后端 | [FastAPI](https://github.com/fastapi/fastapi) · Uvicorn · [SQLAlchemy](https://github.com/sqlalchemy/sqlalchemy) · [Alembic](https://github.com/sqlalchemy/alembic) · Pydantic | API、SSE 任务进度、ORM、数据库迁移与契约模型 |
| 前端与测试 | [React 18](https://github.com/facebook/react) · [Vite](https://github.com/vitejs/vite) · [TanStack Query](https://github.com/TanStack/query) · [lightweight-charts](https://github.com/tradingview/lightweight-charts) · [Vitest](https://github.com/vitest-dev/vitest) · [Playwright](https://github.com/microsoft/playwright) | Web 界面、K 线/净值图、数据请求与组件 / E2E 测试 |

## 界面预览

| 今日建议 | 看盘与回测 |
| --- | --- |
| ![今日建议](docs/screenshots/today.png) | ![看盘与回测](docs/screenshots/stock.png) |

| 因子实验室 | 数据与系统 |
| --- | --- |
| ![因子实验室](docs/screenshots/research.png) | ![数据与系统](docs/screenshots/system.png) |

## 快速开始

```bash
uv sync
```

启动 API（端口 8001）：

```bash
uv run uvicorn mqt.api.app:app --reload --host 127.0.0.1 --port 8001 --app-dir src
```

启动 Web（端口 5175）：

```bash
cd web && npm install && npm run dev
```

## 数据仓库

```bash
uv run mqt refresh 600519 000001 300750   # 下载/补齐全量日线（前复权）
uv run mqt status                          # 仓库状态
```

**数据政策：仅保留 2014 年以来的数据**（约 12 年完整周期，含 2015 股灾/2016 熔断/2018 熊市）。全局起点见 `mqt.config.DATA_START`。

**存储分层**：主库 `mqt.db` 只存行情/估值/财务/任务（约 2GB）；研究面板缓存 `factor_panel_cache` 拆到独立 `mqt-cache.db`（可整库删除重建，`MQT_CACHE_DATABASE_URL` 可覆盖路径）。缓存库不参与备份，主库备份按 `MQT_BACKUP_KEEP`（默认 3）滚动保留。

**维护命令**：

```bash
uv run mqt benchmark-refresh          # 拉取沪深300全收益指数（含分红）作为回测基准
uv run mqt doctor                    # 仓库体检（OHLC/估值/财务/缓存/任务 完整性巡检）
uv run mqt backup                    # 一致性备份（VACUUM INTO → backups/）
uv run mqt restore <备份路径>         # 从备份恢复（自动留 pre-restore 备份）
uv run mqt prune --before 20140101   # 裁剪起点之前的数据
uv run mqt compact                   # WAL 截断 + VACUUM + 研究缓存淘汰
uv run mqt cache --limit 20          # 按指纹查看缓存体积/因子数/最后更新日
uv run mqt cache-migrate             # 旧库迁移：主库 factor_panel_cache → mqt-cache.db 并删旧表
uv run mqt schema                    # 显式 schema 版本 + 核心表完整性
uv run mqt constituents refresh       # 默认积累 300/500/1000/上证50 成分股快照
# 开启 MQT_AUTO_DOWNLOAD 后，API 进程会每 30 天自动刷新 300/500/1000/上证50 快照
uv run mqt constituents status       # 查看已有成分股快照
uv run mqt export-parquet            # 导出 bars/valuation 为 Parquet（DuckDB 列式分析）
```

### 每日自动更新

收盘后补数有两条路，二选一即可：

**1. API 进程内（最简单，要求 API 常驻）**

```bash
MQT_AUTO_DOWNLOAD=1 uv run uvicorn mqt.api.app:app --host 127.0.0.1 --port 8001 --app-dir src
```

启动后先补一次，之后每 15 分钟检查一次；交易日 16:30 之后串行执行
「股票池 → 日线增量 → 龙虎榜 → 估值」，指数成分股每 30 天刷新。
状态见 `GET /api/v1/market/status` 的 `auto_sync` 字段。

**2. macOS launchd（推荐：API 没开也会跑）**

```bash
bash scripts/install_daily_update.sh            # 安装，工作日 16:45 执行
launchctl kickstart -k gui/$(id -u)/com.mqt.daily-update  # 立即试跑
bash scripts/install_daily_update.sh uninstall  # 卸载
```

计划任务调用 `mqt daily-update`（等价于手动跑一次上面的四步），日志在
`logs/daily-update.log`。两条路共用下载锁，同时开着也不会重复写库。

**研究自动刷新**

研究链是月频的，新数据只有形成新的月末截面才值得重跑。`research-refresh` 会自己判断：

```bash
uv run mqt research-refresh --check    # 只看是否到期
uv run mqt research-refresh            # 到期才跑 cross_ic → combo → regime → timing
uv run mqt research-refresh --force    # 强制重跑
```

launchd 已配置工作日 18:30 执行；平时是 no-op，只有出现新的月末截面（且数据任务已结束）
才真正跑。日志在 `logs/research-refresh.log`。重跑后会写入新的 `mining_tasks`，首页
自动读取最新一组结果。

**收益口径纪律**（详见 `.prd/PRD.md` §收益口径纪律）——违反会静默歪曲"超额"：

1. 个股收益必须含分红（`bars` 统一 qfq）；
2. **基准必须用全收益指数**（沪深300 → `H00300`），禁用价格指数做超额分母
   （实测差 +2.45 pp/年）；`benchmark_kind=price` 属口径降级，日志会告警；
3. 跨频率（日/周/月）对比必须在共同月度网格上做（`kernels.to_monthly_grid`）；
4. `horizon` 必须与截面间距一致（否则重叠标签给出伪影，看 `horizon_aligned`）；
5. 任何结论必须同时声明数据窗口与口径（起点/复权/基准/频率/horizon）；
6. 任何回测/组合结论必须声明是否含执行约束（`execution_constraints`，默认开，历史
   `BacktestRun` 记录于 params.execution_constraints）；关闭约束的结果仅与旧口径可比。

**观测**：API 日志为结构化单行，含请求级归因 `[req=<id>] [sid=<会话>]`（可用请求头
`X-Request-ID` / `X-Session-ID` 传入，否则自动生成并回写 `X-Request-ID`）。

**前端验收**：组件测试用 `npm --prefix web test`，真实浏览器流程用 `npm --prefix web run e2e`（Playwright，首次需 `npx playwright install chromium`）。

**API 契约同步**：后端契约变更后需重新生成前端类型（CI 会做双向漂移检查）：

```bash
uv run python scripts/export_openapi.py   # 导出 web/openapi.json
cd web && npm run gen:api                 # 生成 src/api-types.ts
```

**列表端点分页**：`/backtests`、`/factors`、`/research/ml-models`、`/research/learned-factors`
统一支持 `?limit=&offset=`，响应含 `count/total/limit/offset`。

SQLite 落在 `mqt.db`（相对启动进程工作目录，可设 `QUANTTRADE_DATABASE_URL`）。

**数据库迁移**：启动时 `init_db()` 自动执行 Alembic `upgrade head`；旧的 `create_all` 库首次
启动会补齐历史增量列并标记基线。手动排查：

```bash
uv run alembic current                    # 当前版本
uv run alembic upgrade head               # 升级到最新
uv run alembic revision --autogenerate -m "描述"   # 改模型后生成迁移
```

**后台任务与进度**：研究任务进研究线程池（`MQT_RESEARCH_WORKERS`，默认 2），下载任务独占
下载线程池；`POST /api/v1/{research|market}/task/{id}/cancel` 为协作式取消（排队中立即移除，
运行中在当前步骤结束后退出）。前端用 SSE（`/task/{id}/events`）接收进度，连接不可用时自动
回退 2 秒轮询。

## 路线图

- ✅ P0 骨架 + 数据仓库 + K线页
- ✅ P1 指标/策略/回测（pandas-ta + vectorbt + empyrical，5 内置策略 + 沪深300 基准 + 月度热力图 + 交易明细）
- ✅ P2a 策略/因子自定义（表达式引擎 asteval + 因子库 CRUD + 规则策略 entry/exit 表达式 + 因子预览）
- ✅ R1-R5 研究：因子 IC/分层分析 · 模板扫描因子发现 · 简易 ML（GBM+Lasso 双模型 walk-forward 无前视预测 → 信号回测）
- ✅ 因子深挖：30 参数化模板（动量/反转/波动/量价/形态/分布 6 类 70+ 条目）+ 40 个向量化算子（Parkinson/GK 波动、Amihud、zscore、rank_ts、量价相关、自相关、OBV 斜率…）+ 多语句表达式
- ✅ 基本面管道：估值（日频 PE/PB/市值）+ 财务（季频 ROE/毛利率/增速，公告日规则对齐防前视）+ 大类别因子分类（技术面/基本面/行业板块/资金筹码）
- ✅ Barra 框架因子补齐（72 个）：BP/CF-P/ROA/盈利稳定性/应计利润/EPS与资产增速/动量加速度/Beta/特质波动/布林宽度/均线偏离/非线性市值
- ✅ 行业板块：东财主/同花顺备降级，90 板块并发刷新（~1 分钟），行业动量/相对强度轮动排名
- ✅ 全市场数据：股票池 5500+ 只 + 全量日线（**2014 年以来**约 12 年，含 2015 股灾/2016 熔断/2018 熊市完整周期；多进程并发 + 增量续传 + 后台任务进度）
- ✅ 全量因子挖掘：月末截面 IC（全市场 600 只×75 因子 52s），42 个有效因子；结果符合 A 股实证（低波动/低流动性异象、短期反转、动量负 IC）
- ✅ 截面 ML：跨股票 GBM（按日期前 60% 训练、后 40% 留出测试，单次拟合），Top/Bottom 分层组合；截面滚动重训与 Lasso 对照待实现
- ✅ P2 参数扫描接口与热力图 + 因子条件扫描器（性能验收待补）
- ⚠️ P3 本地模拟盘已实现持仓、成交、结算和仓位上限；Broker 抽象、自动调度及连续一周验收未完成
- ⬜ P4 组合优化细化 / 实盘接入（QMT / Ptrade，Broker 接口第二实现，另议）

## 因子体系（Barra 框架对照）

大类别：**技术面**（动量/反转/波动/量价/形态/分布 46 个）· **基本面**（估值/质量/成长 23 个）· **行业板块**（3 个）。

Barra 十大风格全部可计算：Beta / Momentum / Size / Earnings Yield / Residual Volatility / Growth / Book-to-Price / Leverage / Liquidity / Non-linear Size。

**数据缺口（免费源暂无，未接入）**：换手率（缺流通股本历史）、股息率与 PS（百度估值接口失效）、EV/EBITDA、分析师一致预期（预期 EPS/盈利修正）、买卖价差盘口、宏观利率/信用利差、北向资金个股历史（下一步 P2c）。

## 测试

```bash
uv run pytest tests/        # 合成数据，不联网
cd web && npm run build
```


## 正确性修复与使用口径

修复记录和逐项验证见 [repair-validation.md](docs/repair-validation.md)。

- 单股 ML 每轮只使用标签结束日期早于预测日期的训练样本，缺失特征不改变标签到期日。
- 行情刷新会修正已存在日期；`inserted` 仍只统计新增行。数据修订令牌同时使旧面板缓存和 Parquet 快照失效。旧快照需重新导出才能复用；仓库修订后首次研究可能需要重算。
- 策略与 ML 信号按收盘后可知处理，统一下一根日线开盘成交。执行约束默认开启：涨跌停（板块阈值随制度日期变化，执行日开盘触板即不可成交）与停牌（零成交/缺行）的信号顺延至下一可成交日（最多 3 天，过期丢弃）；A 股买入按 100 股整手取整（资金不足一手的信号作废），整手股数按第一遍权益两遍收敛。判定基于 qfq 价格推导（库内 `change_pct` 恒为 NULL，仅东财降级路径积累真值，有真值时优先）；qfq 在除息日失真，可能偶发误判。港股不施加涨跌停约束。组合链（combo/regime/timing）同样接入：开盘涨停买不进的票留现金顺延下月，跌停卖不出的旧仓保留计收益，换手成本只对实际成交部分计费（截面面板 v10 起缓存持久化执行日可成交标志）。
- 模拟盘目标权重以调仓前总资产计算；权重和小于 1 时保留现金，超过 1 时先归一化，再施加单票上限，上限截断部分继续留现金。模拟盘为手动收盘价成交与盯市模型，不代表真实券商撮合。费用口径与回测对齐：双边佣金 0.03%、卖出印花税 0.05%；买入按 100 股整手取整，资金不足时按可用现金（含佣金）收缩手数。
- 下载任务使用与 SQLite 文件相邻的 `.download.lock` 文件互斥（macOS/Linux）；不要删除运行中的锁文件，进程退出会由系统释放锁。
- 因子列表自动读取全部分页。组合方法统一命名为“波动率倒数加权”；旧 API 值 `risk_parity` 仅作为兼容别名，返回 `inverse_volatility`。所有方法执行单票上限，股票数 × 上限不足 1 时拒绝请求；倒数权重触及上限后重新分配剩余资金。
- 已保存的旧模型、预测和回测结果不自动改写；比较新旧结果前应重新训练、回测并注明上述执行口径。

## 工程收敛与验收边界（2026-09-20）

| 项目 | 当前实现 | 验收边界 |
| --- | --- | --- |
| 研究页面 | 九个独立标签组件，表单状态及请求逻辑抽入各自 hook | 前端状态回归、TypeScript 和生产构建；未做全页面人工交互验收 |
| API 契约 | JSON 成功响应显式建模，业务类型由 OpenAPI 生成；异步结果入库前校验 | 合成报告和临时库测试；研究诊断扩展字段保留为 JSON |
| 组合优化 | 等权、波动率倒数加权、最大夏普、有效前沿；严格检查可行上限 | 合成价格约束测试；未实现等风险贡献算法 |
| 研究进阶 | 假因子校准、聚类去重、正交化、择时、轻量 LSTM 已有实现 | 算法回归通过不等于真实样本 alpha 有效或所有链路无前视 |
| 性能与运行 | 参数扫描、扫描器、手动模拟盘已有实现 | 全市场耗时、连续一周自动运行仍待验收；文中历史耗时与 IC 不是本轮重测结果 |

更新契约后运行 `python scripts/export_openapi.py` 和 `npm --prefix web run gen:api`，一并提交 `web/openapi.json` 与 `web/src/api-types.ts`。具体测试记录见上面的修复验收文档。


## 研究正确性更新（2026-10-08）

截面 ML、样本外组合/regime 按 `label_end < 测试首日` 清除跨界训练标签；择时只用标签在决策日前全部到期的完整截面 IC。面板缓存版本为 v7：包含标签到期日，保留 float64 精度，部分更新保持请求股票行序。旧缓存不删除，首次请求会用新指纹重算；缺少标签到期日期的外部面板必须重新构建。

研究服务保留请求选出的股票池，修复 `max_stocks=5000` 被内部默认值截成 3000 的问题。缓存内存预算按 float64 及收益列估算；默认月频大面板的存储和读取量会增加。

v7 双态/三态组合加入指数收益对照；全收益指数读取使用 `adjust=none`，结果标明实际使用的基准。指数缺期时不计算年化超额，真实零收益保留。旧研究结论需按新口径重跑。测试与固定快照复现见 [研究正确性验收](docs/research-correctness-2026-10-08.md)。

## Metron 联动（模型选择后端）

MQT 负责数据与回测，Metron 负责回答「这批因子里哪个模型最稳健、是不是搜出来的运气」。
两边 pandas 版本不同（MQT 3.x / Metron 2.x），通过 subprocess + CSV/JSON 隔离，不互相 import。

```bash
# 从真实因子面板跑一次 Metron 模型选择，报告写入 data/research-evidence/metron-<name>/
uv run python scripts/metron_select.py --factors mom reversal --start 2022-01-01 --name my_check

# Python API：自定义表达式驱动的特征集
from mqt.research.expr_to_metron import run_expr_metron
result = run_expr_metron(panel, expressions=["mom", "rank(close)"], name="expr_select")
```

- `src/mqt/research/metron_bridge.py`：面板 → Metron 契约映射，硬隔离 fwd_ret/执行元数据不进特征。
- `src/mqt/research/expr_to_metron.py`：MQT 表达式引擎 → Metron 特征集，带准入检查（常量/共线/缺失）。
- 未到期标签自动丢弃；极端收益只告警不裁剪。
- 需要 Metron 在 `~/Documents/My Projects/Metron`，或用 `METRON_ROOT` / `METRON_PYTHON` 环境变量覆盖。

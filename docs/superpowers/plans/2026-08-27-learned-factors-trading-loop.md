# Learned Factors + Trading Loop Implementation Plan

> **For agentic workers:** Implement knife-by-knife. Each knife ends with pytest + ruff + web build for touched surfaces.

**Goal:** Persist cross-ML / LSTM scores+weights, then sequentially ship screener, calibrated IC threshold, combo-with-learned-factors, portfolio, param scan, paper trading.

**Architecture:** `learned_factors` + `learned_factor_values` in SQLite. Train endpoints optionally upsert. Screener/combo join learned columns onto the month-end panel. Portfolio/paper consume screener symbols. Param scan loops `run_backtest_on_df`.

**Tech Stack:** FastAPI, SQLAlchemy/SQLite, sklearn, PyTorch, PyPortfolioOpt, React/Vite.

## Global Constraints

- Python 3.12, `uv run pytest tests/` + `uv run ruff check src/ tests/` + `cd web && npm run build`
- No new dependencies unless existing stack cannot do the job (joblib comes with sklearn; PyPortfolioOpt already listed)
- Chinese UI copy; API errors in Chinese
- Do not productize high-turnover monthly Top-K as the default recommendation

## Files

- `src/mqt/db/models.py` — LearnedFactor, LearnedFactorValue, PaperAccount/Position/Fill
- `src/mqt/research/learned_factors.py` — serialize, upsert, attach, rescore
- `src/mqt/research/ic_report.py` — return fit + full test predictions
- `src/mqt/research/deep_factor.py` — return state_dict + full test predictions
- `src/mqt/research/screener.py` — condition filter on latest cross-section
- `src/mqt/research/portfolio.py` — PyPortfolioOpt wrappers
- `src/mqt/research/paper.py` — broker + daily mark
- `src/mqt/backtest/scan.py` — 10×10 param grid
- `src/mqt/api/routes/mining.py` — save flags; calibrated min_abs_ic
- `src/mqt/api/routes/learned.py` — list/delete/rescore
- `src/mqt/api/routes/screener.py` / `portfolio.py` / `paper.py` / `backtests.py`
- `web/src/api.ts` + tab components
- tests under `tests/research/` and `tests/api/test_smoke.py`

## Knives

- [ ] 0 Persist ML/DL scores + weights
- [ ] 1 Screener tab
- [ ] 2 Calibrated IC threshold on cross-ic
- [ ] 3 Combo joins learned columns
- [ ] 4 Portfolio tab
- [ ] 5 Param-scan heatmap
- [ ] 6 Paper trading tab

import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { cancelMarketTask, comboBacktest, crossIc, crossMl, getMarketStatus, getResearchOverview, refreshUniverse, startMarketDownload, type ComboResult, type CrossIcResult, type CrossIcRow, type CrossMlResult, type MarketStatus } from "../../api";
import { pollMiningTask } from "../../researchTask";

export function useMining({ onError }: { onError: (msg: string) => void }) {
  const queryClient = useQueryClient();
  const statusQuery = useQuery({
    queryKey: ["market-status"],
    queryFn: getMarketStatus,
    refetchInterval: (query) =>
      query.state.data?.task?.status === "running" ? 2000 : false,
  });
  const overviewQuery = useQuery({
    queryKey: ["research-overview"],
    queryFn: getResearchOverview,
  });
  const status = (statusQuery.data ?? null) as MarketStatus | null;

  useEffect(() => {
    if (statusQuery.error) onError((statusQuery.error as Error).message);
  }, [statusQuery.error, onError]);
  type Freq = "D" | "W" | "M";
  const DEFAULT_HORIZON: Record<Freq, string> = { D: "1", W: "5", M: "20" };
  const [maxStocks, setMaxStocks] = useState("600");
  const [freq, setFreq] = useState<Freq>("W");
  const [horizon, setHorizon] = useState("5");
  const [start, setStart] = useState("20230101");

  const changeFreq = (next: Freq) => {
    setFreq(next);
    setHorizon(DEFAULT_HORIZON[next]);
  };
  const [fundamentalCols, setFundamentalCols] = useState("");
  const [ranking, setRanking] = useState<CrossIcRow[]>([]);
  const [screened, setScreened] = useState(0);
  const [staleCount, setStaleCount] = useState(0);

  useEffect(() => {
    const ovFactors = overviewQuery.data?.factors;
    if (ranking.length === 0 && ovFactors && ovFactors.length > 0) {
      const mapped: CrossIcRow[] = ovFactors.map((f) => ({
        factor: f.factor,
        name: f.name,
        group: f.group,
        category: f.category,
        ic_mean: f.ic_mean,
        ic_ir: f.ic_ir,
        ic_positive_ratio: f.ic_positive_ratio,
        samples: 0,
        recent_ic: f.recent_ic ?? null,
        stale: f.stale,
        sign_flip: f.sign_flip,
        recent_pass: f.recent_pass ?? null,
      }));
      setRanking(mapped);
      setScreened(mapped.length);
      setStaleCount(mapped.filter((x) => x.stale).length);
    }
  }, [overviewQuery.data, ranking.length]);
  const [cacheInfo, setCacheInfo] = useState<string | null>(null);
  const [mlResult, setMlResult] = useState<CrossMlResult | null>(null);
  const [comboResult, setComboResult] = useState<ComboResult | null>(null);
  const [topNFactors, setTopNFactors] = useState("10");
  const [topK, setTopK] = useState("20");
  const [fee, setFee] = useState("0.0003");
  const [market, setMarket] = useState<"A" | "HK">("A");
  const [busy, setBusy] = useState<"universe" | "download" | "ic" | "ml" | "combo" | null>(null);

  const loadStatus = async () => {
    await queryClient.invalidateQueries({ queryKey: ["market-status"] });
  };

  const doCancelDownload = async () => {
    if (!status?.task) return;
    try {
      const r = await cancelMarketTask(status.task.id);
      onError(r.message || `下载任务${r.status === "cancelled" ? "已取消" : "取消请求已提交"}`);
      await loadStatus();
    } catch (e) {
      onError((e as Error).message);
    }
  };

  const doRefreshUniverse = async (target: "A" | "HK" = market) => {
    setBusy("universe");
    try {
      const r = await refreshUniverse(target);
      const extra = r.delisted.length > 0 ? `，疑似退市 ${r.delisted.length} 只` : "";
      const label = target === "HK" ? "港股" : "A 股";
      onError(`${label}股票池刷新完成：共 ${r.total} 只（新增 ${r.added}，改名 ${r.renamed}${extra}）`);
      await loadStatus();
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const doDownload = async (mode: "missing" | "update" = "missing", target: "A" | "HK" = market) => {
    setBusy("download");
    try {
      const r = await startMarketDownload(6, mode, target);
      const label = target === "HK" ? "港股" : "A 股";
      onError(
        mode === "update"
          ? `${label}增量更新已启动（${r.task?.total ?? "?"} 只，补最新行情）`
          : `${label}日线下载已启动（${r.task?.total ?? "?"} 只）`,
      );
      await loadStatus();
      window.setTimeout(() => void loadStatus(), 3000);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const doMine = async (refresh = false) => {
    setBusy("ic");
    try {
      const { task_id } = await crossIc({
        freq,
        max_stocks: Number(maxStocks) || 600,
        horizon: Number(horizon) || Number(DEFAULT_HORIZON[freq]),
        start: start.trim() || undefined,
        refresh,
        fundamental_cols: parseCols(fundamentalCols),
        market,
      });
      const task = await pollMiningTask(task_id, onError);
      if (task.status === "failed") {
        onError(task.message || "挖掘任务失败");
        return;
      }
      const r = task.result as CrossIcResult | null;
      if (!r) {
        onError("挖掘任务无结果");
        return;
      }
      setRanking(r.ranking);
      setScreened(r.screened);
      setStaleCount(r.stale_count ?? 0);
      setCacheInfo(formatCache(r.cache, r.symbols));
      const excluded = r.excluded_factors ?? [];
      const cal = r.calibrated_threshold != null ? `，校准阈值 ${r.calibrated_threshold}` : "";
      const staleNote = (r.stale_count ?? 0) > 0 ? `，其中 ${r.stale_count} 个近 12 期已失效` : "";
      onError(
        `挖掘完成：${r.symbols} 只股票 × ${r.horizon} 日预测，筛出 ${r.screened} 个有效因子${cal}${staleNote}` +
          (excluded.length > 0
            ? `；已排除 ${excluded.length} 个需基本面列的因子（勾选基本面列后启用）`
            : ""),
      );
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const doMl = async () => {
    if (ranking.length < 3) {
      onError("请先运行因子挖掘，用 Top 因子作为特征");
      return;
    }
    setBusy("ml");
    try {
      const features = ranking.slice(0, 8).map((r) => r.factor);
      const { task_id } = await crossMl({
        freq,
        features,
        max_stocks: Number(maxStocks) || 600,
        horizon: Number(horizon) || 20,
        start: start.trim() || undefined,
        top_k: 20,
        fundamental_cols: parseCols(fundamentalCols),
        market,
      });
      const task = await pollMiningTask(task_id, onError);
      if (task.status === "failed") {
        onError(task.message || "截面 ML 失败");
        return;
      }
      const r = task.result as CrossMlResult | null;
      if (!r) {
        onError("截面 ML 无结果");
        return;
      }
      setMlResult(r);
      const saved = r.saved ? `，已保存为因子 ${r.saved.key}（${r.saved.n_values} 条得分）` : "";
      onError(`截面 ML 完成：样本 ${r.samples}，测试段 IC ${r.test_ic}${saved}`);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const doCombo = async () => {
    if (ranking.length < 3) {
      onError("请先运行因子挖掘");
      return;
    }
    setBusy("combo");
    try {
      const { task_id } = await comboBacktest({
        freq,
        top_n_factors: Number(topNFactors) || 10,
        max_stocks: Number(maxStocks) || 600,
        horizon: Number(horizon) || Number(DEFAULT_HORIZON[freq]),
        start: start.trim() || undefined,
        top_k: Number(topK) || 20,
        fee: Number(fee) || 0,
      });
      const task = await pollMiningTask(task_id, onError);
      if (task.status === "failed") {
        onError(task.message || "组合回测失败");
        return;
      }
      const r = task.result as ComboResult | null;
      if (!r) {
        onError("组合回测无结果");
        return;
      }
      setComboResult(r);
      onError(`组合回测完成：${r.months} 期月度调仓，年化 ${r.metrics.annual_return == null ? "暂无统计" : (r.metrics.annual_return * 100).toFixed(1) + "%"}`);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const parseCols = (text: string) =>
    text
      .split(/[,，\s]+/)
      .map((c) => c.trim())
      .filter(Boolean);

  const formatCache = (c: { hit: number; computed: number; cached_at: string | null }, total: number) => {
    if (c.computed === 0 && c.hit === total) {
      return `缓存命中 ${c.hit}/${total} 只 · ${(c.cached_at ?? "").slice(0, 16).replace("T", " ")}`;
    }
    if (c.hit === 0 && c.computed === total) return "全新计算（未命中缓存）";
    return `缓存命中 ${c.hit} 只 · 重算 ${c.computed} 只`;
  };

  const task = status?.task;
  const taskRunning = task?.status === "running";
  const taskPct = task && task.total > 0 ? Math.round((task.done / task.total) * 100) : 0;

  return { status, maxStocks, setMaxStocks, freq, setFreq: changeFreq, horizon, setHorizon, start, setStart, fundamentalCols, setFundamentalCols, ranking, screened, staleCount, cacheInfo, mlResult, comboResult, topNFactors, setTopNFactors, topK, setTopK, fee, setFee, market, setMarket, busy, doRefreshUniverse, doDownload, doCancelDownload, doMine, doMl, doCombo, task, taskRunning, taskPct };
}

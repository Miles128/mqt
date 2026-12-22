import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  compactSystem,
  createSystemBackup,
  exportSystemParquet,
  getMarketStatus,
  getSystemBackups,
  getSystemCache,
  getSystemConstituents,
  getSystemDoctor,
  getSystemSchema,
  refreshSystemBenchmark,
  refreshSystemConstituents,
} from "../api";
import {
  downloadFinancialData,
  downloadMarketData,
  refreshMarketUniverse,
  updateDailyData,
} from "../dataUpdate";

const levelIcon: Record<string, string> = { ok: "✓", warn: "⚠", error: "✗" };

export function SystemPanel({ open, onClose }: { open: boolean; onClose: () => void }) {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [dataMarket, setDataMarket] = useState<"A" | "HK">("A");

  const doctor = useQuery({ queryKey: ["system-doctor"], queryFn: getSystemDoctor, enabled: open });
  const schema = useQuery({ queryKey: ["system-schema"], queryFn: getSystemSchema, enabled: open });
  const cache = useQuery({ queryKey: ["system-cache"], queryFn: () => getSystemCache(20), enabled: open });
  const backups = useQuery({ queryKey: ["system-backups"], queryFn: getSystemBackups, enabled: open });
  const constituents = useQuery({
    queryKey: ["system-constituents"],
    queryFn: getSystemConstituents,
    enabled: open,
  });
  const market = useQuery({ queryKey: ["market-status"], queryFn: getMarketStatus, enabled: open });

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  const run = async (label: string, fn: () => Promise<string>) => {
    setBusy(label);
    setNote(null);
    try {
      const message = await fn();
      setNote(message);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["system-doctor"] }),
        queryClient.invalidateQueries({ queryKey: ["system-schema"] }),
        queryClient.invalidateQueries({ queryKey: ["system-cache"] }),
        queryClient.invalidateQueries({ queryKey: ["system-backups"] }),
        queryClient.invalidateQueries({ queryKey: ["system-constituents"] }),
        queryClient.invalidateQueries({ queryKey: ["market-status"] }),
      ]);
    } catch (e) {
      setNote(`${label}失败：${(e as Error).message}`);
    } finally {
      setBusy(null);
    }
  };

  const schemaData = schema.data;
  const doctorData = doctor.data;
  const cacheStats = cache.data?.stats;
  const autoSync = market.data?.auto_sync;

  return (
    <div className="modal-backdrop" onClick={onClose} role="presentation">
      <div
        className="system-panel"
        role="dialog"
        aria-modal="true"
        aria-label="数据与系统"
        onClick={(event) => event.stopPropagation()}
      >
        <header className="glossary-head">
          <div>
            <div className="eyebrow">数据与系统</div>
            <h2>数据维护与系统状态</h2>
            <p>仓库体检、缓存/备份、基准与成分股刷新、Parquet 导出；破坏性操作（裁剪/恢复）仍保留 CLI。</p>
          </div>
          <button className="btn btn-ghost" onClick={onClose} aria-label="关闭数据与系统面板">
            关闭
          </button>
        </header>

        <div className="system-grid">
          <div className="system-stat">
            <span>Schema</span>
            <b>{schemaData ? `v${schemaData.stored_version ?? "?"}` : "—"}</b>
            <small>{schemaData ? `代码 v${schemaData.schema_version} · ${schemaData.tables} 表` : "加载中"}</small>
          </div>
          <div className="system-stat">
            <span>主库</span>
            <b>{schemaData?.db_mb != null ? `${schemaData.db_mb} MB` : "—"}</b>
            <small>空闲页 {schemaData?.freelist_pages ?? "—"}</small>
          </div>
          <div className="system-stat">
            <span>研究缓存</span>
            <b>{cacheStats ? `${cacheStats.blob_mb} MB` : "—"}</b>
            <small>{cacheStats ? `${cacheStats.fingerprints} 指纹 / ${cacheStats.rows.toLocaleString()} 行` : "加载中"}</small>
          </div>
          <div className="system-stat">
            <span>自动同步</span>
            <b>{autoSync?.enabled ? "已开启" : "未开启"}</b>
            <small>{autoSync?.last_success ? `上次成功 ${autoSync.last_success}` : "MQT_AUTO_DOWNLOAD 控制"}</small>
          </div>
        </div>

        <div className="system-actions">
          <button className="btn" disabled={busy !== null} onClick={() => void doctor.refetch()}>
            {doctor.isFetching ? "体检中…" : "重新体检"}
          </button>
          <button
            className="btn"
            disabled={busy !== null}
            onClick={() =>
              void run("备份", async () => {
                const r = await createSystemBackup();
                return `备份完成：${r.path}（${r.mb} MB）`;
              })
            }
          >
            {busy === "备份" ? "备份中…" : "创建备份"}
          </button>
          <button
            className="btn btn-solid"
            disabled={busy !== null}
            onClick={() =>
              void run("每日更新", async () => {
                await updateDailyData((message) => setNote(message));
                return "一键每日更新完成（股票池 / 日线 / 龙虎榜 / 估值）";
              })
            }
          >
            {busy === "每日更新" ? "更新中…" : "一键每日更新（A 股）"}
          </button>
          <button
            className="btn"
            disabled={busy !== null}
            onClick={() =>
              void run("基准刷新", async () => {
                const r = await refreshSystemBenchmark();
                return `基准 ${r.symbol}：新增 ${r.inserted} / 修正 ${r.updated}，最新 ${r.last_date}`;
              })
            }
          >
            {busy === "基准刷新" ? "刷新中…" : "刷新全收益基准"}
          </button>
          <button
            className="btn"
            disabled={busy !== null}
            onClick={() =>
              void run("成分股刷新", async () => {
                const r = await refreshSystemConstituents();
                const detail = Object.entries(r.snapshots)
                  .map(([code, row]) => `${code} ${String((row as { rows?: number }).rows ?? "")}`)
                  .join(" · ");
                return `成分股快照已刷新：${detail}`;
              })
            }
          >
            {busy === "成分股刷新" ? "刷新中…" : "刷新指数成分股"}
          </button>
          <button
            className="btn"
            disabled={busy !== null}
            onClick={() =>
              void run("Parquet 导出", async () => {
                const r = await exportSystemParquet();
                const detail = r.tables
                  .map((t) => `${String(t.table)} ${Number(t.rows ?? 0).toLocaleString()} 行`)
                  .join(" / ");
                return `Parquet 导出完成：${detail}`;
              })
            }
          >
            {busy === "Parquet 导出" ? "导出中…" : "导出 Parquet"}
          </button>
          <button
            className="btn"
            disabled={busy !== null}
            onClick={() => {
              if (!window.confirm("将压缩主库并清理研究缓存，可能耗时且期间写入变慢，确认继续？")) return;
              void run("压缩", async () => {
                const r = await compactSystem();
                return `压缩完成：清理缓存 ${r.cache_removed} 行 / 淘汰 ${r.cache_evicted} 指纹，缓存现 ${r.cache_stats.blob_mb} MB`;
              });
            }}
          >
            {busy === "压缩" ? "压缩中…" : "压缩并清理缓存"}
          </button>
        </div>

        {note && <div className="system-note">{note}</div>}

        <section className="system-section">
          <div className="list-head">
            <h3>行情与数据下载</h3>
            <label className="field system-market">
              <span className="field-label">市场</span>
              <select value={dataMarket} onChange={(e) => setDataMarket(e.target.value as "A" | "HK")}>
                <option value="A">A 股</option>
                <option value="HK">港股</option>
              </select>
            </label>
          </div>
          <div className="system-actions">
            <button
              className="btn"
              disabled={busy !== null}
              onClick={() =>
                void run("刷新股票池", () => refreshMarketUniverse(dataMarket, setNote))
              }
            >
              {busy === "刷新股票池" ? "刷新中…" : `刷新${dataMarket === "HK" ? "港股" : "A 股"}股票池`}
            </button>
            <button
              className="btn"
              disabled={busy !== null}
              onClick={() =>
                void run("增量行情", () => downloadMarketData("update", dataMarket, setNote))
              }
            >
              {busy === "增量行情" ? "更新中…" : "增量更新行情"}
            </button>
            <button
              className="btn"
              disabled={busy !== null}
              onClick={() =>
                void run("缺失日线", () => downloadMarketData("missing", dataMarket, setNote))
              }
            >
              {busy === "缺失日线" ? "下载中…" : "下载缺失日线"}
            </button>
            <button
              className="btn"
              disabled={busy !== null}
              onClick={() => void run("财务下载", () => downloadFinancialData(setNote))}
            >
              {busy === "财务下载" ? "下载中…" : "下载全市场财务"}
            </button>
          </div>
        </section>

        <section className="system-section">
          <div className="list-head">
            <h3>仓库体检</h3>
            <span className="muted small">
              {doctorData
                ? `${(doctorData.status ?? "").toUpperCase()}${doctorData.checked_at ? ` · ${doctorData.checked_at}` : ""}`
                : "检查中…"}
            </span>
          </div>
          {doctorData && (
            <div className="doctor-list">
              {(doctorData.findings ?? []).map((f) => (
                <div className={`doctor-row ${f.level}`} key={`${f.check}-${f.detail}`}>
                  <span className="doctor-mark">{levelIcon[f.level] ?? "·"}</span>
                  <span className="doctor-check">{f.check}</span>
                  <span className="doctor-detail">{f.detail || (f.count != null ? String(f.count) : "")}</span>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="system-section">
          <div className="list-head">
            <h3>备份文件（最近 30 份）</h3>
            <span className="muted small">备份库为一致性快照；缓存库不备份</span>
          </div>
          {(backups.data?.items?.length ?? 0) > 0 ? (
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr><th>文件名</th><th className="num">大小</th><th>修改时间</th></tr>
                </thead>
                <tbody>
                  {(backups.data?.items ?? []).map((b) => (
                    <tr key={b.path}>
                      <td>{b.name}</td>
                      <td className="num">{b.mb} MB</td>
                      <td>{b.modified_at.replace("T", " ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="muted small">暂无备份文件，点击「创建备份」生成第一份。</div>
          )}
        </section>

        <section className="system-section">
          <div className="list-head">
            <h3>指数成分股快照</h3>
          </div>
          {(constituents.data?.items?.length ?? 0) > 0 ? (
            <div className="doctor-list">
              {(constituents.data?.items ?? []).map((row) => (
                <div className="doctor-row ok" key={row.index_code}>
                  <span className="doctor-mark">✓</span>
                  <span className="doctor-check">{row.index_code}</span>
                  <span className="doctor-detail">
                    {row.snapshots} 份 · {row.first_as_of} ~ {row.last_as_of} · 最新 {row.latest_rows} 只
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <div className="muted small">暂无成分股快照，点击「刷新指数成分股」积累。</div>
          )}
        </section>

        <section className="system-section">
          <div className="list-head">
            <h3>研究缓存指纹（Top {cache.data?.fingerprints?.length ?? 0}）</h3>
          </div>
          {(cache.data?.fingerprints?.length ?? 0) > 0 ? (
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr><th>指纹</th><th className="num">行数</th><th className="num">体积</th><th className="num">因子</th><th>写入时间</th></tr>
                </thead>
                <tbody>
                  {(cache.data?.fingerprints ?? []).map((f) => (
                    <tr key={f.params_fp}>
                      <td><span className="num">{f.params_fp.slice(0, 12)}</span></td>
                      <td className="num">{f.rows}</td>
                      <td className="num">{f.mb} MB</td>
                      <td className="num">{f.factors}</td>
                      <td>{f.computed_at?.replace("T", " ").slice(0, 16) ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="muted small">暂无研究缓存。</div>
          )}
        </section>
      </div>
    </div>
  );
}

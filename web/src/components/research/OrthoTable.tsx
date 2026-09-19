import { type OrthoResult } from "../../api";

export function OrthoTable({ result }: { result: OrthoResult }) {
  return (
    <div className="chart-card">
      <div className="chart-card-title">
        正交对照{result.lhb_rows != null ? ` · 龙虎榜 ${result.lhb_rows} 行` : ""}
        {result.missing_risk_keys.length > 0 ? ` · 缺风险列 ${result.missing_risk_keys.join(",")}` : ""}
      </div>
      <div className="table-scroll">
        <table className="data-table">
          <thead>
            <tr>
              <th>因子</th>
              <th className="num">IC</th>
              <th className="num">ICIR</th>
              <th className="num">正交 IC</th>
              <th className="num">正交 ICIR</th>
              <th className="num">ΔIC</th>
            </tr>
          </thead>
          <tbody>
            {result.report.map((r) => (
              <tr key={r.factor}>
                <td>{r.factor}</td>
                <td className={`num ${r.ic_mean >= 0 ? "up" : "down"}`}>{r.ic_mean.toFixed(4)}</td>
                <td className="num">{r.ic_ir.toFixed(2)}</td>
                <td className="num">{r.ortho_ic_mean?.toFixed(4) ?? "—"}</td>
                <td className="num">{r.ortho_ic_ir?.toFixed(2) ?? "—"}</td>
                <td className={`num ${(r.ic_delta ?? 0) >= 0 ? "up" : "down"}`}>
                  {r.ic_delta != null ? r.ic_delta.toFixed(4) : "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

import { useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { deleteLearnedFactor, getLearnedFactors } from "../../api";

export function LearnedFactorsPanel({ onError }: { onError: (msg: string) => void }) {
  const queryClient = useQueryClient();
  const query = useQuery({ queryKey: ["learned-factors"], queryFn: getLearnedFactors });

  useEffect(() => {
    if (query.error) onError((query.error as Error).message);
  }, [query.error, onError]);

  const factors = query.data?.factors ?? [];
  const remove = async (id: number, name: string) => {
    try {
      await deleteLearnedFactor(id);
      await queryClient.invalidateQueries({ queryKey: ["learned-factors"] });
      onError(`已删除学习因子：${name}`);
    } catch (e) {
      onError((e as Error).message);
    }
  };

  return (
    <section className="chart-card learned-panel">
      <div className="list-head">
        <span className="chart-card-title">已保存的学习因子（{query.data?.total ?? factors.length}）</span>
        <span className="muted small">截面 ML / LSTM 训练产物，可用于选股条件与择时</span>
      </div>
      {factors.length === 0 ? (
        <div className="panel-empty">暂无学习因子。完成一次截面 ML 或深度学习因子训练后会自动出现在这里。</div>
      ) : (
        <div className="table-scroll">
          <table className="data-table">
            <thead>
              <tr>
                <th>名称</th>
                <th>标识</th>
                <th>类型</th>
                <th className="num">得分条数</th>
                <th className="num">测试 IC</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {factors.map((f) => {
                const testIc = f.metrics.test_ic;
                return (
                  <tr key={f.id}>
                    <td>{f.name}</td>
                    <td><span className="num">{f.key}</span></td>
                    <td>{f.kind}</td>
                    <td className="num">{f.n_values.toLocaleString()}</td>
                    <td className="num">{typeof testIc === "number" ? testIc.toFixed(4) : "—"}</td>
                    <td className="num">
                      <button className="btn btn-ghost" onClick={() => void remove(f.id, f.name)}>
                        删除
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

import { useEffect } from "react";

const TERMS: { term: string; plain: string }[] = [
  { term: "指标（因子）", plain: "从价格、成交量、财务数据里算出来的一个分数，用来给股票排序。" },
  { term: "IC", plain: "指标排名和未来涨跌的相关程度。绝对值 0.03 以上，才算有一点预测力。" },
  { term: "ICIR", plain: "预测力稳不稳。越高，说明不是某一段时间碰巧有效。" },
  { term: "回测", plain: "用历史数据模拟「如果当时按这个规则买卖」，看会赚还是会亏。" },
  { term: "年化收益", plain: "把一段时间的总收益，折算成平均每年赚多少。" },
  { term: "最大回撤", plain: "从最高点跌到最低点，最多亏过多少。越小越拿得住。" },
  { term: "夏普", plain: "每承受一点波动，换来多少收益。一般大于 1 算不错。" },
  { term: "超额", plain: "比大盘或一篮子参照股票多赚出来的部分。" },
  { term: "样本外", plain: "模型训练时没看过的数据，用来检验它是不是只会背答案。" },
  { term: "容量", plain: "资金变大后，买卖冲击成本会不会把超额收益吃掉。" },
  { term: "换手", plain: "一段时间内股票被买卖替换的比例。越高，交易成本越大。" },
  { term: "龙虎榜", plain: "交易所公布的异常波动股票买卖席位，用来观察大资金动向。" },
  { term: "择时", plain: "判断什么时候该持有、什么时候该空仓，而不是一直满仓。" },
  { term: "行业轮动", plain: "资金在不同行业之间切换。近期强的行业，可能还会强一段。" },
  { term: "walk-forward", plain: "按时间往前滚动训练和检验，避免用未来数据预测过去。" },
];

export function Glossary({ open, onClose }: { open: boolean; onClose: () => void }) {
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;
  return (
    <div className="modal-backdrop" onClick={onClose} role="presentation">
      <div
        className="glossary"
        role="dialog"
        aria-modal="true"
        aria-label="术语表"
        onClick={(event) => event.stopPropagation()}
      >
        <header className="glossary-head">
          <div>
            <div className="eyebrow">白话解释</div>
            <h2>术语表</h2>
            <p>先看人话，再看数字。这里解释界面里最常出现的词。</p>
          </div>
          <button className="btn btn-ghost" onClick={onClose} aria-label="关闭术语表">
            关闭
          </button>
        </header>
        <div className="glossary-grid">
          {TERMS.map((item) => (
            <div className="glossary-item" key={item.term}>
              <b>{item.term}</b>
              <span>{item.plain}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

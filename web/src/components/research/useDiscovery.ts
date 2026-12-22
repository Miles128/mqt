import { useState } from "react";
import { createFactor, discoverFactors, type DiscoveryCandidate } from "../../api";

export function useDiscovery({ current, factors, onError, onFactorAdded }: { current: string;
factors: { key: string }[];
onError: (msg: string) => void;
onFactorAdded: () => Promise<void>; }) {
  const [horizon, setHorizon] = useState("5");
  const [candidates, setCandidates] = useState<DiscoveryCandidate[]>([]);
  const [busy, setBusy] = useState(false);

  const run = async () => {
    setBusy(true);
    try {
      const r = await discoverFactors(current, Number(horizon) || 5);
      setCandidates(r.candidates);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const saveAsFactor = async (c: DiscoveryCandidate) => {
    const key = c.label.replace(/[^a-zA-Z0-9_]/g, "_");
    if (factors.some((f) => f.key === key)) {
      onError(`因子名 ${key} 已存在`);
      return;
    }
    try {
      await createFactor({
        key,
        name: c.label,
        expression: c.expression,
        description: `因子发现于 ${current}（${c.template} 模板）`,
      });
      await onFactorAdded();
      onError(`已保存因子 ${key}`);
    } catch (e) {
      onError((e as Error).message);
    }
  };

  return { horizon, setHorizon, candidates, busy, run, saveAsFactor };
}

import { useState } from "react";
import { trainMl, type MlReport } from "../../api";

export function useMl({ current, onError }: { current: string; onError: (msg: string) => void }) {
  const [name, setName] = useState("");
  const [horizon, setHorizon] = useState("5");
  const [report, setReport] = useState<MlReport | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async () => {
    setBusy(true);
    try {
      const r = await trainMl(current, name.trim() || `${current} ML`, Number(horizon) || 5);
      setReport(r);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const maxImportance = Math.max(...(report?.importance.map((i) => i.importance) ?? [1]));

  return { name, setName, horizon, setHorizon, report, busy, run, maxImportance };
}

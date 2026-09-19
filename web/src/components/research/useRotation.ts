import { useState } from "react";
import { refreshAllBoards, sectorRotation, type RotationRow } from "../../api";

export function useRotation({ onError }: { onError: (msg: string) => void }) {
  const [horizon, setHorizon] = useState("20");
  const [rows, setRows] = useState<RotationRow[]>([]);
  const [asOf, setAsOf] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async (h?: number) => {
    setBusy(true);
    try {
      const r = await sectorRotation(h ?? (Number(horizon) || 20));
      setRows(r.ranking);
      setAsOf(r.as_of);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const refreshData = async () => {
    setBusy(true);
    try {
      const r = await refreshAllBoards();
      onError(`已刷新 ${r.refreshed}/${r.boards} 个行业板块`);
      await run();
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return { horizon, setHorizon, rows, asOf, busy, run, refreshData };
}

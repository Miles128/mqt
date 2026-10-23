import { useId } from "react";

export function Sparkline({
  values,
  color = "var(--accent)",
  height = 44,
  fill = true,
}: {
  values: number[];
  color?: string;
  height?: number;
  fill?: boolean;
}) {
  const id = useId().replace(/:/g, "");
  const clean = values.filter((v) => Number.isFinite(v));
  if (clean.length < 2) {
    return <div className="spark-empty" style={{ height }} aria-hidden="true" />;
  }
  const min = Math.min(...clean);
  const max = Math.max(...clean);
  const span = max - min || 1;
  const points = clean.map((v, i) => {
    const x = (i / (clean.length - 1)) * 100;
    const y = 30 - ((v - min) / span) * 26;
    return [x, y] as const;
  });
  const line = points.map(([x, y]) => `${x.toFixed(2)},${y.toFixed(2)}`).join(" ");
  const area = `0,32 ${line} 100,32`;
  return (
    <svg
      className="spark"
      viewBox="0 0 100 32"
      preserveAspectRatio="none"
      style={{ height, color }}
      aria-hidden="true"
    >
      <defs>
        <linearGradient id={`sg-${id}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="currentColor" stopOpacity="0.22" />
          <stop offset="100%" stopColor="currentColor" stopOpacity="0" />
        </linearGradient>
      </defs>
      {fill && <polygon points={area} fill={`url(#sg-${id})`} />}
      <polyline
        points={line}
        fill="none"
        stroke="currentColor"
        strokeWidth="1.4"
        strokeLinejoin="round"
        strokeLinecap="round"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}

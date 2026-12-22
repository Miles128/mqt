import { useEffect, useRef } from "react";
import { createChart, ColorType, type IChartApi, type ISeriesApi } from "lightweight-charts";
import type { TimePoint } from "../api";

interface Props {
  title: string;
  series: { name: string; data: TimePoint[]; color: string }[];
  area?: { name: string; data: TimePoint[]; color: string };
}

function cssVar(name: string, fallback: string): string {
  if (typeof window === "undefined") return fallback;
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
}

function resolveColor(color: string): string {
  const match = color.match(/^var\((--[\w-]+)\)$/);
  return match ? cssVar(match[1], color) : color;
}

export function LineChart({ title, series, area }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<"Line" | "Area">[]>([]);

  useEffect(() => {
    if (!containerRef.current) return;
    const chart = createChart(containerRef.current, {
      layout: {
        background: { type: ColorType.Solid, color: cssVar("--surface-1", "#ffffff") },
        textColor: cssVar("--muted", "#556070"),
        fontFamily: "'JetBrains Mono Variable', ui-monospace, monospace",
        fontSize: 11,
      },
      grid: {
        vertLines: { color: "rgba(15, 23, 42, 0.06)" },
        horzLines: { color: "rgba(15, 23, 42, 0.06)" },
      },
      rightPriceScale: { borderColor: cssVar("--border", "#e5e9f0") },
      timeScale: { borderColor: cssVar("--border", "#e5e9f0") },
      autoSize: true,
      crosshair: {
        vertLine: { color: cssVar("--border-bright", "#d0d8e2"), labelBackgroundColor: cssVar("--surface-3", "#eef1f5") },
        horzLine: { color: cssVar("--border-bright", "#d0d8e2"), labelBackgroundColor: cssVar("--surface-3", "#eef1f5") },
      },
    });
    chartRef.current = chart;
    return () => {
      chart.remove();
      chartRef.current = null;
      seriesRef.current = [];
    };
  }, []);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    for (const s of seriesRef.current) chart.removeSeries(s);
    seriesRef.current = [];
    if (area) {
      const s = chart.addAreaSeries({
        lineColor: resolveColor(area.color),
        topColor: "rgba(37, 99, 235, 0.12)",
        bottomColor: "rgba(37, 99, 235, 0.01)",
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
      });
      s.setData(area.data);
      seriesRef.current.push(s);
    }
    for (const line of series) {
      const s = chart.addLineSeries({
        color: resolveColor(line.color),
        lineWidth: 2,
        priceLineVisible: false,
        lastValueVisible: false,
      });
      s.setData(line.data);
      seriesRef.current.push(s);
    }
  }, [series, area]);

  useEffect(() => {
    chartRef.current?.timeScale().fitContent();
  }, [title]);

  return (
    <div className="chart-card">
      <div className="chart-card-title">
        {title}
        {area && <span className="legend" style={{ color: area.color }}>· {area.name}</span>}
        {series.map((s) => (
          <span key={s.name} className="legend" style={{ color: s.color }}>
            · {s.name}
          </span>
        ))}
      </div>
      <div ref={containerRef} className="chart" />
    </div>
  );
}

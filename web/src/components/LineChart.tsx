import { useEffect, useRef } from "react";
import { createChart, ColorType, type IChartApi, type ISeriesApi } from "lightweight-charts";
import type { TimePoint } from "../api";

interface Props {
  title: string;
  series: { name: string; data: TimePoint[]; color: string }[];
  area?: { name: string; data: TimePoint[]; color: string };
}

export function LineChart({ title, series, area }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<"Line" | "Area">[]>([]);

  useEffect(() => {
    if (!containerRef.current) return;
    const chart = createChart(containerRef.current, {
      layout: {
        background: { type: ColorType.Solid, color: "#ffffff" },
        textColor: "#64748b",
        fontFamily: "SF Mono, Menlo, monospace",
        fontSize: 11,
      },
      grid: {
        vertLines: { color: "rgba(37, 45, 59, 0.5)" },
        horzLines: { color: "rgba(37, 45, 59, 0.5)" },
      },
      rightPriceScale: { borderColor: "#e2e8f0" },
      timeScale: { borderColor: "#e2e8f0" },
      autoSize: true,
      crosshair: {
        vertLine: { color: "#cbd5e1", labelBackgroundColor: "#f1f5f9" },
        horzLine: { color: "#cbd5e1", labelBackgroundColor: "#f1f5f9" },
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
        lineColor: area.color,
        topColor: "rgba(59, 158, 255, 0.12)",
        bottomColor: "rgba(59, 158, 255, 0.01)",
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
      });
      s.setData(area.data);
      seriesRef.current.push(s);
    }
    for (const line of series) {
      const s = chart.addLineSeries({
        color: line.color,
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

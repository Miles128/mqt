import { useEffect, useRef } from "react";
import { createChart, ColorType, type IChartApi, type ISeriesApi } from "lightweight-charts";
import type { Bar } from "../api";

interface Props {
  bars: Bar[];
  symbol: string;
  mas: number[];
}

const UP = "#f04a3a";
const DOWN = "#0fa47f";
const MA_COLORS = ["#3b9eff", "#c9a227", "#b07ae8", "#5cb0ff"];

export function KLineChart({ bars, symbol, mas }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const volumeRef = useRef<ISeriesApi<"Histogram"> | null>(null);
  const maRef = useRef<Map<number, ISeriesApi<"Line">>>(new Map());

  useEffect(() => {
    if (!containerRef.current) return;
    const chart = createChart(containerRef.current, {
      layout: {
        background: { type: ColorType.Solid, color: "#11151c" },
        textColor: "#94a3b8",
        fontFamily: "SF Mono, Menlo, monospace",
        fontSize: 11,
      },
      grid: {
        vertLines: { color: "rgba(37, 45, 59, 0.5)" },
        horzLines: { color: "rgba(37, 45, 59, 0.5)" },
      },
      crosshair: {
        mode: 0,
        vertLine: { color: "#354055", labelBackgroundColor: "#1c2433" },
        horzLine: { color: "#354055", labelBackgroundColor: "#1c2433" },
      },
      rightPriceScale: { borderColor: "#252d3b" },
      timeScale: { borderColor: "#252d3b", timeVisible: false },
      autoSize: true,
    });
    candleRef.current = chart.addCandlestickSeries({
      upColor: UP,
      downColor: DOWN,
      wickUpColor: UP,
      wickDownColor: DOWN,
      borderVisible: false,
    });
    volumeRef.current = chart.addHistogramSeries({
      priceFormat: { type: "volume" },
      priceScaleId: "volume",
    });
    chart.priceScale("volume").applyOptions({ scaleMargins: { top: 0.8, bottom: 0 } });
    chartRef.current = chart;
    return () => {
      chart.remove();
      chartRef.current = null;
      maRef.current.clear();
    };
  }, []);

  useEffect(() => {
    const chart = chartRef.current;
    const candle = candleRef.current;
    const volume = volumeRef.current;
    if (!chart || !candle || !volume) return;
    candle.setData(
      bars.map((b) => ({
        time: b.date,
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
      })),
    );
    const volColors = bars.map((b) => ({
      time: b.date,
      value: b.volume,
      color: b.close >= b.open ? "rgba(240, 74, 58, 0.45)" : "rgba(15, 164, 127, 0.45)",
    }));
    volume.setData(volColors);
  }, [bars]);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    for (const [period, series] of maRef.current) {
      if (!mas.includes(period)) {
        chart.removeSeries(series);
        maRef.current.delete(period);
      }
    }
    if (bars.length === 0) return;
    mas.forEach((period, idx) => {
      let series = maRef.current.get(period);
      if (!series) {
        series = chart.addLineSeries({
          color: MA_COLORS[idx % MA_COLORS.length],
          lineWidth: 1,
          priceLineVisible: false,
          lastValueVisible: false,
        });
        maRef.current.set(period, series);
      }
      const data: { time: string; value: number }[] = [];
      let sum = 0;
      for (let i = 0; i < bars.length; i++) {
        sum += bars[i].close;
        if (i >= period - 1) {
          data.push({ time: bars[i].date, value: +(sum / period).toFixed(3) });
          sum -= bars[i - period + 1].close;
        }
      }
      series.setData(data);
    });
  }, [bars, mas]);

  useEffect(() => {
    chartRef.current?.timeScale().fitContent();
  }, [symbol, bars.length]);

  return <div ref={containerRef} className="chart" />;
}

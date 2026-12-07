import {
  Area,
  ComposedChart,
  CartesianGrid,
  Line,
  ReferenceArea,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { MetricSeries } from "../api/types";
import type { AnomalySpan } from "../lib/chart";
import { toChartPoints } from "../lib/chart";
import { formatValue } from "../lib/format";

interface Props {
  series: MetricSeries;
  spans: AnomalySpan[];
}

const DAY = 24 * 3_600_000;

export function PowerChart({ series, spans }: Props) {
  const points = toChartPoints(series.points, series.resolution);
  const domain: [number, number] = [Date.parse(series.start), Date.parse(series.end)];
  const long = domain[1] - domain[0] > DAY;
  const tick = (t: number) =>
    new Date(t).toLocaleString(undefined, long ? { weekday: "short", hour: "2-digit" } : { hour: "2-digit", minute: "2-digit" });
  const unit = series.unit;

  return (
    <figure className="chart">
      <ResponsiveContainer width="100%" height={320}>
        <ComposedChart data={points} margin={{ top: 12, right: 16, bottom: 4, left: 4 }}>
          <defs>
            <pattern id="anomaly-hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <rect width="6" height="6" fill="var(--anomaly-fill)" />
              <line x1="0" y1="0" x2="0" y2="6" stroke="var(--anomaly)" strokeWidth="1.5" />
            </pattern>
          </defs>
          <CartesianGrid stroke="var(--grid)" vertical={false} />
          <XAxis
            dataKey="t"
            type="number"
            scale="time"
            domain={domain}
            allowDataOverflow
            tickFormatter={tick}
            stroke="var(--muted)"
            tick={{ fontSize: 12 }}
            minTickGap={48}
          />
          <YAxis
            stroke="var(--muted)"
            tick={{ fontSize: 12 }}
            width={56}
            tickFormatter={(v: number) => (unit ? `${Math.round(v)} ${unit}` : String(Math.round(v)))}
          />
          {spans.map((span) => (
            <ReferenceArea
              key={span.id}
              x1={span.x1}
              x2={span.x2}
              fill="url(#anomaly-hatch)"
              stroke="var(--anomaly)"
              strokeOpacity={0.8}
              ifOverflow="hidden"
              label={
                span.ongoing
                  ? { value: "ongoing", position: "insideTopRight", fill: "var(--anomaly)", fontSize: 11 }
                  : undefined
              }
            />
          ))}
          <Area
            dataKey="range"
            stroke="none"
            fill="var(--trace)"
            fillOpacity={0.14}
            isAnimationActive={false}
            name="Min to max"
          />
          <Line
            dataKey="value"
            stroke="var(--trace)"
            strokeWidth={1.75}
            dot={false}
            isAnimationActive={false}
            name={series.resolution === "raw" ? "Power" : "Average power"}
          />
          <Tooltip
            labelFormatter={(t) => new Date(Number(t)).toLocaleString()}
            formatter={(v) =>
              v === null || v === undefined
                ? "no data"
                : Array.isArray(v)
                ? `${formatValue(Number(v[0]), unit)} to ${formatValue(Number(v[1]), unit)}`
                : formatValue(Number(v), unit)
            }
          />
        </ComposedChart>
      </ResponsiveContainer>
      <figcaption>
        {series.metric} at {series.resolution === "raw" ? "full (1 s)" : series.resolution} resolution
        {series.resolution !== "raw" && ", line is the average, band the min to max"}
        {spans.length > 0 && `; hatched spans are Anomalies`}
      </figcaption>
    </figure>
  );
}

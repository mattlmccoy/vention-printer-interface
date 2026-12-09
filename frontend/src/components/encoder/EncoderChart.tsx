import { linePath, yDomain } from "../../lib/encoder.ts";

export interface ChartSeries { label: string; color: string; points: { x: number; y: number }[]; dashed?: boolean; dots?: boolean }

/** A small line chart for the encoder views: several series on one y axis, a zero line, three y
 *  ticks and a legend. `minHalf` keeps a near-flat series (a good residual) from being blown up
 *  into noise that looks alarming. */
export function EncoderChart({ series, xLabel, yUnit, height = 160, minHalf = 0, band }: {
  series: ChartSeries[]; xLabel: string; yUnit: string; height?: number; minHalf?: number;
  band?: number;  // shade ±band around zero (a tolerance)
}) {
  const W = 560, H = height, padL = 52, padR = 10, padT = 8, padB = 26;
  const xs = series.flatMap((s) => s.points.map((p) => p.x)).filter(Number.isFinite);
  const ys = series.flatMap((s) => s.points.map((p) => p.y));
  if (xs.length < 2) return <div className="chart-empty">no data</div>;
  const xMin = Math.min(...xs), xMax = Math.max(...xs);
  const { yMin, yMax } = yDomain(band ? [...ys, band, -band] : ys, true, minHalf);
  const box = { x0: padL, x1: W - padR, y0: padT, y1: H - padB };
  const dom = { xMin, xMax, yMin, yMax };
  const sy = (y: number) => box.y1 - ((y - yMin) / (yMax - yMin)) * (box.y1 - box.y0);
  const sx = (x: number) => box.x0 + ((x - xMin) / (xMax - xMin || 1)) * (box.x1 - box.x0);
  const ticks = [yMin + (yMax - yMin) * 0.1, (yMin + yMax) / 2, yMax - (yMax - yMin) * 0.1];
  const fmt = (v: number) => (Math.abs(yMax - yMin) < 2 ? v.toFixed(2) : Math.abs(yMax - yMin) < 50 ? v.toFixed(1) : v.toFixed(0));
  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" style={{ display: "block" }} role="img" aria-label={`${series.map((s) => s.label).join(", ")} against ${xLabel}`}>
        {band ? <rect x={box.x0} y={sy(band)} width={box.x1 - box.x0} height={sy(-band) - sy(band)} fill="var(--live, #2e7d32)" opacity={0.08} /> : null}
        <line x1={box.x0} x2={box.x1} y1={sy(0)} y2={sy(0)} stroke="var(--line, #888)" strokeWidth={1} />
        {ticks.map((t) => (
          <g key={t}>
            <line x1={box.x0 - 3} x2={box.x0} y1={sy(t)} y2={sy(t)} stroke="var(--line, #888)" />
            <text x={box.x0 - 6} y={sy(t) + 3} textAnchor="end" fontSize={10} fill="var(--muted, #999)">{fmt(t)}</text>
          </g>
        ))}
        <text x={4} y={padT + 8} fontSize={10} fill="var(--faint, #888)">{yUnit}</text>
        <text x={box.x0} y={H - 6} fontSize={10} fill="var(--muted, #999)">{xMin.toFixed(xMax - xMin < 10 ? 1 : 0)}</text>
        <text x={box.x1} y={H - 6} fontSize={10} textAnchor="end" fill="var(--muted, #999)">{xMax.toFixed(xMax - xMin < 10 ? 1 : 0)} {xLabel}</text>
        {series.map((s) => s.dots
          ? <g key={s.label}>{s.points.filter((p) => Number.isFinite(p.x) && Number.isFinite(p.y)).map((p, i) => <circle key={i} cx={sx(p.x)} cy={sy(p.y)} r={1.6} fill={s.color} opacity={0.7} />)}</g>
          : <path key={s.label} d={linePath(s.points, box, dom)} fill="none" stroke={s.color} strokeWidth={1.4} strokeDasharray={s.dashed ? "4 3" : undefined} />)}
      </svg>
      <div className="enc-legend">{series.map((s) => <span key={s.label}><i style={{ background: s.color }} />{s.label}</span>)}</div>
    </div>
  );
}

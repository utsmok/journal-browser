/** A bare trend line: one polyline per run of non-null values, no axes.
 * Nulls break the line instead of dropping to zero. Colors come from the
 * caller as CSS color strings; `var(--primary)` is the fallback. */
export type SparklineProps = {
  values: (number | null)[];
  color?: string;
  width?: number;
  height?: number;
  ariaLabel: string;
};

export function Sparkline({
  values,
  color = "var(--primary)",
  width = 120,
  height = 32,
  ariaLabel,
}: SparklineProps) {
  const n = values.length;
  const max = Math.max(1, ...values.filter((v): v is number => v !== null));
  const runs: string[] = [];
  let current: string[] = [];
  for (const [i, v] of values.entries()) {
    if (v === null) {
      if (current.length > 1) runs.push(current.join(" "));
      current = [];
    } else {
      current.push(`${((i + 0.5) / n) * 100},${100 - (v / max) * 100}`);
    }
  }
  if (current.length > 1) runs.push(current.join(" "));
  return (
    <span>
      <svg
        role="img"
        aria-label={ariaLabel}
        width={width}
        height={height}
        viewBox="0 0 100 100"
        preserveAspectRatio="none"
        className="block"
      >
        {runs.map((points) => (
          <polyline
            key={points}
            points={points}
            fill="none"
            stroke={color}
            strokeWidth={2}
            strokeLinecap="round"
            strokeLinejoin="round"
            vectorEffect="non-scaling-stroke"
          />
        ))}
      </svg>
      <span className="sr-only">
        <table>
          <caption>{ariaLabel}</caption>
          <tbody>
            <tr>
              {values.map((v, i) => (
                <td key={i}>{v === null ? "—" : v.toLocaleString("en")}</td>
              ))}
            </tr>
          </tbody>
        </table>
      </span>
    </span>
  );
}

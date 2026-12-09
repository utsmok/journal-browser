import type { AgeMixGroup } from "@/components/cited/shared";

/** One citing year of the age mix: the bucket shares in percent (summing
 * to 100), the row total, and the median age. */
export type AgeMixRow = {
  citingYear: number;
  total: number;
  median: number | null;
  shares: Record<AgeMixGroup | "under0", number>;
};

export type AgeMixHeatmap = {
  x_years: number[];
  y_years: number[];
  cells: number[][];
  earlier: number[];
};

/** The bucket of one citing age. */
function bucketOf(age: number): AgeMixGroup | "under0" {
  if (age < 0) return "under0";
  if (age <= 1) return "0-1";
  if (age <= 5) return "2-5";
  if (age <= 10) return "6-10";
  if (age <= 15) return "11-15";
  if (age <= 20) return "16-20";
  return "21+";
}

/** Turn the age heatmap (citing year x publication year, with the pre-
 * 1990 references folded into `earlier`) into one row per citing year.
 * Age is citing year minus publication year; references published before
 * the first column count at `citing - first column + 1`, which puts them
 * in the "21 or more" bucket exactly once that age reaches 21 (every
 * citing year from 2010 with columns from 1990). The median is the first
 * age where the cumulative count reaches half of the row. */
export function ageMixRows(heatmap: AgeMixHeatmap): AgeMixRow[] {
  const { x_years, y_years, cells, earlier } = heatmap;
  const firstColumn = x_years[0];
  return y_years.map((citingYear, row) => {
    const counts: Record<AgeMixGroup | "under0", number> = {
      under0: 0,
      "0-1": 0,
      "2-5": 0,
      "6-10": 0,
      "11-15": 0,
      "16-20": 0,
      "21+": 0,
    };
    // (age, count) pairs for the median; the pre-column references join
    // at their imputed age.
    const byAge = new Map<number, number>();
    const add = (age: number, n: number) => {
      if (n <= 0) return;
      counts[bucketOf(age)] += n;
      byAge.set(age, (byAge.get(age) ?? 0) + n);
    };
    const rowCells = cells[row] ?? [];
    for (let col = 0; col < x_years.length; col++) {
      add(citingYear - x_years[col], rowCells[col] ?? 0);
    }
    add(citingYear - firstColumn + 1, earlier[row] ?? 0);
    const total = Object.values(counts).reduce((n, c) => n + c, 0);
    let median: number | null = null;
    if (total > 0) {
      let cumulative = 0;
      for (const age of [...byAge.keys()].sort((a, b) => a - b)) {
        cumulative += byAge.get(age) ?? 0;
        if (cumulative >= total / 2) {
          median = age;
          break;
        }
      }
    }
    const shares = { ...counts };
    for (const key of Object.keys(shares) as (keyof typeof shares)[]) {
      shares[key] = total > 0 ? (counts[key] / total) * 100 : 0;
    }
    return { citingYear, total, median, shares };
  });
}

export const GREEN = "#22D3EE";
export const PALETTE = ["#22D3EE", "#C084FC", "#FB923C", "#34D399"];

const DATE = /^\d{4}-\d{2}-\d{2}/;
const NUM = /^-?\d+(\.\d+)?$/;

function isNumeric(values) {
  return values.length > 0 && values.every((v) => v === null || typeof v === "number" || (typeof v === "string" && NUM.test(v)));
}

function isDate(values) {
  return values.length > 0 && values.every((v) => typeof v === "string" && DATE.test(v));
}

export function label(name) {
  return /^_col_\d+$/.test(name) ? "Valeur" : name;
}

/** Module D : choisit automatiquement un graphique adapté au résultat. */
export function suggestChart(columns, rows) {
  if (!rows.length || !columns.length) return null;
  const col = (i) => rows.map((r) => r[i]);
  const numeric = columns.map((_, i) => isNumeric(col(i)));
  const dates = columns.map((_, i) => isDate(col(i)));
  const num = (v) => (v === null ? null : Number(v));

  if (rows.length === 1 && columns.length === 1 && numeric[0]) {
    return { kind: "kpi", value: num(rows[0][0]), label: label(columns[0]) };
  }

  const dateIdx = dates.findIndex(Boolean);
  const numIdx = numeric.map((n, i) => (n && !dates[i] ? i : -1)).filter((i) => i >= 0);

  if (dateIdx >= 0 && numIdx.length && rows.length > 1) {
    return {
      kind: "line",
      title: "Évolution dans le temps",
      data: numIdx.slice(0, 3).map((i, k) => ({
        x: col(dateIdx), y: col(i).map(num), name: label(columns[i]),
        type: "scatter", mode: rows.length > 40 ? "lines" : "lines+markers", line: { color: PALETTE[k], width: 2 },
      })),
      layout: { xaxis: { title: label(columns[dateIdx]) }, yaxis: { title: numIdx.length === 1 ? label(columns[numIdx[0]]) : "" } },
    };
  }

  const textIdx = columns.findIndex((_, i) => !numeric[i] && !dates[i]);
  if (textIdx >= 0 && numIdx.length) {
    const y = numIdx[0];
    const top = rows.slice(0, 30);
    const horizontal = top.length > 8 || top.some((r) => String(r[textIdx]).length > 12);
    const labels = top.map((r) => String(r[textIdx] ?? "—"));
    const values = top.map((r) => num(r[y]));
    return {
      kind: "bar",
      title: `${label(columns[y])} par ${label(columns[textIdx])}`,
      data: [horizontal
        ? { type: "bar", orientation: "h", y: labels.slice().reverse(), x: values.slice().reverse(), marker: { color: GREEN } }
        : { type: "bar", x: labels, y: values, marker: { color: GREEN } }],
      layout: horizontal
        ? { margin: { l: 160, t: 40, r: 20, b: 50 }, xaxis: { title: label(columns[y]) } }
        : { yaxis: { title: label(columns[y]) } },
      height: horizontal ? Math.max(320, top.length * 24 + 80) : 360,
    };
  }

  if (numIdx.length >= 2 && rows.length > 2) {
    return {
      kind: "scatter",
      title: `${label(columns[numIdx[1]])} selon ${label(columns[numIdx[0]])}`,
      data: [{ type: "scatter", mode: "markers", x: col(numIdx[0]).map(num), y: col(numIdx[1]).map(num), marker: { color: GREEN, opacity: 0.7 } }],
      layout: { xaxis: { title: label(columns[numIdx[0]]) }, yaxis: { title: label(columns[numIdx[1]]) } },
    };
  }
  return null;
}


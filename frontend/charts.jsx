import React, { useEffect, useRef } from "react";
import Plotly from "plotly.js-dist-min";

import { PALETTE, label, suggestChart } from "./chartRules.js";

export { PALETTE, label, suggestChart };

export function Plot({ data, layout, height = 360, filename = "querymind" }) {
  const ref = useRef(null);
  useEffect(() => {
    const node = ref.current;
    Plotly.react(node, data, {
      margin: { t: 40, r: 20, b: 60, l: 70 },
      font: { family: "Manrope, system-ui, sans-serif", size: 12, color: "#C9D2E8" }, colorway: ["#22D3EE", "#C084FC", "#FB923C", "#34D399"],
      xaxis: { gridcolor: "#232B45", zerolinecolor: "#2C3554", ...(layout.xaxis || {}) },
      yaxis: { gridcolor: "#232B45", zerolinecolor: "#2C3554", ...(layout.yaxis || {}) },
      paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
      height,
      ...Object.fromEntries(Object.entries(layout).filter(([k]) => k !== "xaxis" && k !== "yaxis")),
    }, {
      responsive: true, displaylogo: false,
      modeBarButtonsToRemove: ["lasso2d", "select2d"],
      toImageButtonOptions: { format: "png", filename, scale: 2 },
    });
    return () => Plotly.purge(node);
  }, [data, layout, height, filename]);
  return <div ref={ref} className="plot" />;
}

export function ResultChart({ columns, rows }) {
  const chart = suggestChart(columns, rows);
  if (!chart) return null;
  if (chart.kind === "kpi") {
    return <div className="kpi"><span>{chart.label}</span>
      <strong>{chart.value?.toLocaleString("fr-FR", { maximumFractionDigits: 2 })}</strong></div>;
  }
  return <Plot data={chart.data} layout={{ title: { text: chart.title, font: { size: 14 } }, showlegend: chart.data.length > 1, ...chart.layout }}
    height={chart.height} />;
}

export function downloadCsv(columns, rows, filename = "querymind.csv") {
  const cell = (v) => {
    const s = v === null || v === undefined ? "" : String(v);
    return /[";\n,]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const csv = [columns.map(label).map(cell).join(","), ...rows.map((r) => r.map(cell).join(","))].join("\n");
  const url = URL.createObjectURL(new Blob(["\ufeff" + csv], { type: "text/csv;charset=utf-8" }));
  const a = Object.assign(document.createElement("a"), { href: url, download: filename });
  a.click();
  URL.revokeObjectURL(url);
}

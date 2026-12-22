// Tests du module D : choix automatique du graphique.
// Lancement : node --test frontend/tests/chartRules.test.js
import { test } from "node:test";
import assert from "node:assert/strict";
import { label, suggestChart } from "../chartRules.js";

test("une seule valeur -> indicateur (KPI)", () => {
  const chart = suggestChart(["total_revenue"], [["505152392.77"]]);
  assert.equal(chart.kind, "kpi");
  assert.equal(chart.value, 505152392.77);
});

test("dates + montants -> courbe", () => {
  const chart = suggestChart(["sale_date", "revenue"], [["2019-10-01", 10], ["2019-10-02", 12], ["2019-10-03", 9]]);
  assert.equal(chart.kind, "line");
  assert.deepEqual(chart.data[0].x, ["2019-10-01", "2019-10-02", "2019-10-03"]);
  assert.deepEqual(chart.data[0].y, [10, 12, 9]);
});

test("plusieurs mesures dans le temps -> une courbe par mesure (3 au plus)", () => {
  const rows = [["2019-10-01", 1, 2, 3, 4], ["2019-10-02", 2, 3, 4, 5]];
  const chart = suggestChart(["d", "a", "b", "c", "e"], rows);
  assert.equal(chart.kind, "line");
  assert.equal(chart.data.length, 3);
});

test("catégories + montants -> barres verticales", () => {
  const chart = suggestChart(["level1", "revenue"], [["electronics", 30], ["appliances", 20], ["kids", 5]]);
  assert.equal(chart.kind, "bar");
  assert.equal(chart.data[0].orientation, undefined);
});

test("plus de 8 catégories -> barres horizontales, 30 au maximum", () => {
  const rows = Array.from({ length: 40 }, (_, i) => [`marque_${i}`, 100 - i]);
  const chart = suggestChart(["brand_name", "revenue"], rows);
  assert.equal(chart.kind, "bar");
  assert.equal(chart.data[0].orientation, "h");
  assert.equal(chart.data[0].y.length, 30);
});

test("deux mesures numériques -> nuage de points", () => {
  const chart = suggestChart(["frequency", "monetary"], [[1, 10], [2, 30], [5, 80]]);
  assert.equal(chart.kind, "scatter");
});

test("texte seul ou résultat vide -> pas de graphique", () => {
  assert.equal(suggestChart(["brand_name"], [["samsung"], ["apple"]]), null);
  assert.equal(suggestChart(["revenue"], []), null);
});

test("les montants renvoyés en texte par PostgreSQL sont reconnus", () => {
  const chart = suggestChart(["level1", "revenue"], [["electronics", "123.45"], ["kids", "6.70"]]);
  assert.deepEqual(chart.data[0].y, [123.45, 6.7]);
});

test("les colonnes sans nom sont affichées « Valeur »", () => {
  assert.equal(label("_col_0"), "Valeur");
  assert.equal(label("revenue"), "revenue");
});

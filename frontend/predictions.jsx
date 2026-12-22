import React, { useEffect, useState } from "react";
import { PALETTE, Plot } from "./charts.jsx";

const DAYS = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"];
const pct = (v) => (100 * v).toLocaleString("fr-FR", { maximumFractionDigits: 1 }) + " %";
const money = (v) => v.toLocaleString("fr-FR", { maximumFractionDigits: 0 }) + " $";
const fr = (v, d = 3) => (v === null || v === undefined ? "—" : Number(v).toLocaleString("fr-FR", { maximumFractionDigits: d }));

export function ClassificationTable({ models, best }) {
  return <div className="scroll"><table aria-label="Modèles de classification">
    <thead><tr><th>Modèle</th><th>AUC ROC</th><th>F1</th><th>Précision</th><th>Rappel</th><th>Exactitude</th></tr></thead>
    <tbody>{models.map((m) => <tr key={m.name} className={m.name === best ? "best" : ""}>
      <th scope="row">{m.name}{m.name === best && " ★"}</th><td>{fr(m.roc_auc)}</td><td>{fr(m.f1)}</td>
      <td>{fr(m.precision)}</td><td>{fr(m.recall)}</td><td>{fr(m.accuracy)}</td></tr>)}</tbody>
  </table></div>;
}

export function RegressionTable({ models, best }) {
  return <div className="scroll"><table aria-label="Modèles de régression">
    <thead><tr><th>Modèle</th><th>MAE ($)</th><th>RMSE ($)</th><th>R²</th><th>MAPE</th></tr></thead>
    <tbody>{models.map((m) => <tr key={m.name} className={m.name === best ? "best" : ""}>
      <th scope="row">{m.name}{m.name === best && " ★"}</th><td>{fr(m.mae, 0)}</td><td>{fr(m.rmse, 0)}</td>
      <td>{fr(m.r2)}</td><td>{m.mape === null ? "—" : fr(m.mape, 1) + " %"}</td></tr>)}</tbody>
  </table></div>;
}

export function ForecastChart({ result }) {
  const data = [
    { x: result.history.map((d) => d.date), y: result.history.map((d) => d.value), name: "Historique", type: "scatter", mode: "lines", line: { color: "#22D3EE", width: 2.5 }, fill: "tozeroy", fillcolor: "rgba(34,211,238,0.08)" },
    { x: result.forecast.map((d) => d.date), y: result.forecast.map((d) => d.value), name: "Prévision", type: "scatter", mode: "lines+markers", line: { color: "#C084FC", width: 3, dash: "dot" }, marker: { size: 7 } },
  ];
  const title = `Chiffre d'affaires journalier ${result.family ? "— " + result.family : "total"} : prévision sur ${result.days} jour${result.days > 1 ? "s" : ""}`;
  return <Plot data={data} layout={{ title: { text: title, font: { size: 14 } }, yaxis: { title: "Dollars" } }} filename="prevision" />;
}

/** Affiche la réponse prédictive d'une question (module B). */
export function PredictionAnswer({ result, compact = false }) {
  return <div className="prediction">
    <p className="muted">{result.explanation}</p>
    {result.task === "classification" ? <>
      <div className="kpi"><span>Probabilité d'achat pour cette session</span><strong>{pct(result.probability)}</strong></div>
      <p className="muted">Session décrite : {result.inputs.n_views} vues, {result.inputs.n_carts} ajout(s) au panier,
        {" "}{DAYS[result.inputs.start_dow]} à {result.inputs.start_hour} h.
        Taux moyen d'achat sur l'ensemble des sessions : {pct(result.base_rate)}.</p>
      {!compact && <ClassificationTable models={result.models} best={result.model} />}
    </> : <>
      <div className="kpi"><span>Chiffre d'affaires prévu sur {result.days} jour{result.days > 1 ? "s" : ""}</span><strong>{money(result.total)}</strong></div>
      <ForecastChart result={result} />
      {!compact && <RegressionTable models={result.models} best={result.model} />}
    </>}
  </div>;
}

/** Onglet « Prédictions » (module C). */
export function Predictions({ token, onUnauthorized, perms }) {
  const [metrics, setMetrics] = useState(null);
  const [error, setError] = useState("");
  const [session, setSession] = useState({ n_views: 8, n_carts: 1, start_hour: 20, start_dow: 5 });
  const [probability, setProbability] = useState(null);
  const [family, setFamily] = useState("");
  const [days, setDays] = useState(7);
  const [forecast, setForecast] = useState(null);
  const headers = { Authorization: "Bearer " + token };

  async function call(path, options = {}) {
    const response = await fetch(path, { ...options, headers: { ...headers, ...(options.headers || {}) } });
    const body = await response.json().catch(() => null);
    if (response.status === 401) onUnauthorized();
    if (!response.ok) throw new Error(typeof body?.detail === "string" ? body.detail : "Service indisponible.");
    return body;
  }

  const [training, setTraining] = useState(null);
  const reload = () => call("/api/predictions/models").then(setMetrics).catch((e) => setError(e.message));
  useEffect(() => { reload(); }, [token]);

  async function validate(task) {
    setError("");
    try { await call("/api/predictions/validate", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ task }) }); reload(); }
    catch (e) { setError(e.message); }
  }

  async function train() {
    setError("");
    try {
      let status = await call("/api/predictions/train", { method: "POST" });
      setTraining(status);
      while (status.state === "running") {
        await new Promise((r) => setTimeout(r, 3000));
        status = await call("/api/predictions/train");
        setTraining(status);
      }
      reload();
    } catch (e) { setError(e.message); }
  }

  const validationBadge = (info, task) => <div className="validation">
    {info.validation
      ? <span className="status ok">Validé par {info.validation.validated_by} le {new Date(info.validation.validated_at).toLocaleString("fr-FR")}</span>
      : <span className="status ko">Non validé : invisible pour les utilisateurs métier</span>}
    {perms.can_validate && !info.validation && <button className="ghost" onClick={() => validate(task)}>Valider ce modèle</button>}
  </div>;

  async function predictSession(event) {
    event.preventDefault();
    setError("");
    try {
      setProbability(await call("/api/predictions/session", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(Object.fromEntries(Object.entries(session).map(([k, v]) => [k, Number(v)]))),
      }));
    } catch (e) { setError(e.message); }
  }

  async function predictSales(event) {
    event.preventDefault();
    setError("");
    try {
      const query = new URLSearchParams({ days: String(days), ...(family ? { family } : {}) });
      setForecast(await call("/api/predictions/forecast?" + query));
    } catch (e) { setError(e.message); }
  }

  if (error && !metrics) return <p role="alert">{error}</p>;
  if (!metrics) return <p role="status">Chargement des modèles…</p>;
  const cls = metrics.session_purchase;
  const reg = metrics.sales_forecast;
  const trainBar = perms.can_train && <section className="train-bar">
    <div><strong>Entraînement des modèles</strong>
      <span className="muted">{training?.state === "running" ? "Entraînement des 8 modèles en cours (1 à 2 minutes)…"
        : training?.state === "done" ? "Terminé : les nouveaux résultats sont affichés. Validez-les à nouveau pour les utilisateurs métier."
        : training?.state === "error" ? "Échec de l'entraînement : consultez la console du backend."
        : "Réentraîne et compare les 4 modèles de classification et les 4 modèles de régression sur la base."}</span></div>
    <button className="cta" disabled={training?.state === "running"} onClick={train}>Réentraîner les modèles</button>
  </section>;
  const field = (name, labelText, props) => <label>{labelText}
    <input type="number" value={session[name]} onChange={(e) => setSession({ ...session, [name]: e.target.value })} required {...props} /></label>;

  return <div className="predictions">
    {error && <p role="alert">{error}</p>}

    {trainBar}
    {cls && <section className="card">
      <h2>Probabilité d'achat pendant une session</h2>
      {validationBadge(cls, "session_purchase")}
      <p className="muted">Classification entraînée sur {cls.n_sessions.toLocaleString("fr-FR")} sessions
        ({pct(cls.positive_rate)} avec achat). Meilleur modèle selon l'AUC ROC : <strong>{cls.best}</strong>.</p>
      <ClassificationTable models={cls.models} best={cls.best} />
      <Plot height={340} filename="courbes_roc" data={[
        ...cls.models.map((m, i) => ({ x: m.roc.fpr, y: m.roc.tpr, name: `${m.name} (${fr(m.roc_auc)})`, type: "scatter", mode: "lines", line: { color: PALETTE[i], width: 2 } })),
        { x: [0, 1], y: [0, 1], showlegend: false, mode: "lines", line: { dash: "dash", color: "#AAAAAA", width: 1 } },
      ]} layout={{ title: { text: "Courbes ROC des 4 modèles", font: { size: 14 } }, xaxis: { title: "Taux de faux positifs" }, yaxis: { title: "Taux de vrais positifs" } }} />
      <form className="grid-form" onSubmit={predictSession}>
        {field("n_views", "Vues", { min: 1, max: 10000 })}
        {field("n_carts", "Ajouts au panier", { min: 0, max: 1000 })}
        {field("start_hour", "Heure de début", { min: 0, max: 23 })}
        <label>Jour<select value={session.start_dow} onChange={(e) => setSession({ ...session, start_dow: e.target.value })}>
          {DAYS.map((d, i) => <option key={d} value={i}>{d}</option>)}</select></label>
        <button>Prédire</button>
      </form>
      {probability && <div className="kpi"><span>Probabilité d'achat ({probability.model})</span><strong>{pct(probability.probability)}</strong></div>}
    </section>}

    {reg && <section className="card">
      <h2>Prévision du chiffre d'affaires journalier</h2>
      {validationBadge(reg, "sales_forecast")}
      <p className="muted">Régression testée sur les {reg.test_days} derniers jours. Meilleur modèle selon la MAE : <strong>{reg.best}</strong>.</p>
      <RegressionTable models={reg.models} best={reg.best} />
      <Plot height={320} filename="test_prevision" data={[
        { x: reg.test_totals.map((d) => d.date), y: reg.test_totals.map((d) => d.actual), name: "Réel", type: "scatter", mode: "lines+markers", line: { color: "#9AA5A0" } },
        { x: reg.test_totals.map((d) => d.date), y: reg.test_totals.map((d) => d.predicted), name: "Prévu", type: "scatter", mode: "lines+markers", line: { color: PALETTE[0] } },
      ]} layout={{ title: { text: "Période de test : chiffre d'affaires réel et prévu", font: { size: 14 } }, yaxis: { title: "Dollars" } }} />
      <form className="grid-form" onSubmit={predictSales}>
        <label>Famille de produits<select value={family} onChange={(e) => setFamily(e.target.value)}>
          <option value="">Toutes</option>{reg.families.map((f) => <option key={f} value={f}>{f}</option>)}</select></label>
        <label>Nombre de jours<input type="number" min={1} max={30} value={days} onChange={(e) => setDays(e.target.value)} /></label>
        <button>Prévoir</button>
      </form>
      {forecast && <><div className="kpi"><span>Total prévu</span><strong>{money(forecast.total)}</strong></div><ForecastChart result={forecast} /></>}
    </section>}
  </div>;
}

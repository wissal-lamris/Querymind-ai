import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource/manrope/400.css";
import "@fontsource/manrope/600.css";
import "@fontsource/manrope/700.css";
import "@fontsource/manrope/800.css";
import "@fontsource/jetbrains-mono/400.css";
import "./style.css";
import { ResultChart, downloadCsv, label as columnLabel, suggestChart } from "./charts.jsx";
import { ClassificationTable, PredictionAnswer, Predictions, RegressionTable } from "./predictions.jsx";
import { Admin } from "./admin.jsx";

async function request(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = body?.detail;
    const message = typeof detail === "string" ? detail
      : typeof detail?.message === "string" ? detail.message
      : "Le service ne répond pas. Vérifiez que le backend est lancé.";
    throw Object.assign(new Error(message), { status: response.status });
  }
  return response.json();
}

function formatCell(value) {
  if (value === null || value === undefined) return "—";
  if (typeof value === "number") return value.toLocaleString("fr-FR");
  if (typeof value === "string" && /^-?\d+(\.\d+)?$/.test(value)) {
    return Number(value).toLocaleString("fr-FR", { maximumFractionDigits: 2 });
  }
  return String(value);
}

function DataTable({ columns, rows }) {
  return <div className="table-wrap"><table aria-label="Résultat">
    <thead><tr>{columns.map((c, i) => <th key={i}>{columnLabel(c)}</th>)}</tr></thead>
    <tbody>{rows.map((row, r) => <tr key={r}>{row.map((v, i) =>
      <td key={i} className={typeof v === "number" || /^-?\d+(\.\d+)?$/.test(String(v)) ? "num" : ""}>{formatCell(v)}</td>)}</tr>)}</tbody>
  </table></div>;
}

function SqlResult({ answer }) {
  const hasChart = suggestChart(answer.columns, answer.rows) !== null;
  const [view, setView] = useState(hasChart ? "chart" : "table");
  return <section className="result" aria-label="Résultat">
    <div className="result-bar">
      <div className="segmented" role="tablist" aria-label="Affichage">
        {hasChart && <button role="tab" aria-selected={view === "chart"} onClick={() => setView("chart")}>Graphique</button>}
        <button role="tab" aria-selected={view === "table"} onClick={() => setView("table")}>Tableau</button>
      </div>
      <p className="result-meta">
        <span>{answer.row_count.toLocaleString("fr-FR")} ligne{answer.row_count > 1 ? "s" : ""}</span>
        <span>{Math.round(answer.execution_time_ms).toLocaleString("fr-FR")} ms</span>
        {answer.attempts.length > 1 && <span className="tag">Requête corrigée automatiquement</span>}
      </p>
      <button type="button" className="ghost" onClick={() => downloadCsv(answer.columns, answer.rows)}>Exporter en CSV</button>
    </div>
    {view === "chart" ? <ResultChart columns={answer.columns} rows={answer.rows} /> : <DataTable columns={answer.columns} rows={answer.rows} />}
  </section>;
}

function Assistant({ token, onUnauthorized, onModel, preset, perms }) {
  const [question, setQuestion] = useState("");
  const [asked, setAsked] = useState("");
  const [asking, setAsking] = useState(false);
  const [answer, setAnswer] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    onModel({ state: "loading" });
    request("/api/assistant/warm-up", { method: "POST", headers: { Authorization: "Bearer " + token }, signal: controller.signal })
      .then(({ model }) => !controller.signal.aborted && onModel({ state: "ready", name: model }))
      .catch((e) => {
        if (controller.signal.aborted) return;
        if (e.status === 401) onUnauthorized();
        onModel({ state: "error", name: e.message });
      });
    return () => controller.abort();
  }, [token]);

  useEffect(() => { if (preset?.text) { setQuestion(preset.text); ask(null, preset.text); } }, [preset]);

  async function ask(event, forced) {
    event?.preventDefault();
    const text = (forced ?? question).trim();
    if (!text) return;
    setAsking(true); setError(""); setAnswer(null); setAsked(text);
    try {
      setAnswer(await request("/api/queries/ask", {
        method: "POST",
        headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
        body: JSON.stringify({ question: text }),
      }));
    } catch (e) {
      if (e.status === 401) onUnauthorized();
      setError(e.message);
    } finally {
      setAsking(false);
    }
  }

  const isPrediction = answer?.status === "prediction";

  return <>
    <section className="hero">
      <h2>L'agent IA qui interroge et prédit votre e&#8209;commerce</h2>
      <p>Posez une question : QueryMind écrit la requête SQL, la vérifie, l'exécute en lecture seule, ou lance le bon modèle de prédiction.</p>
    </section>

    <form onSubmit={ask} className="searchbar">
      <textarea aria-label="Votre question" value={question} onChange={(e) => setQuestion(e.target.value)} rows={2} maxLength={500} required
        placeholder="Posez votre question… par exemple : prévois les ventes de l'électronique pour les 14 prochains jours"
        onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); e.currentTarget.form.requestSubmit(); } }} />
      <button className="cta" disabled={asking || !question.trim()}>{asking ? "Analyse en cours…" : "Poser à l'agent IA"}</button>
    </form>

    {error && <p className="notice error" role="alert">{error}</p>}
    {asking && <p className="notice" role="status">L'agent analyse la question. Une requête SQL prend environ une minute avec Qwen ; une prédiction est immédiate.</p>}

    {answer && <div className="answer">
      <h2 className="answer-title">{asked}</h2>
      {answer.status === "unanswerable" && <p className="notice" role="alert">
        Cette question n'a pas été traitée : elle demande de modifier les données, ou elle ne porte pas sur la boutique REES46.</p>}
      {answer.status === "forbidden" && <p className="notice error" role="alert">{answer.error}</p>}
      {answer.status === "error" && <p className="notice error" role="alert">
        Le modèle n'a pas écrit de requête valide après deux tentatives ({answer.error}). Reformulez la question avec les noms des données, par exemple « marques », « ventes » ou « sessions ».</p>}
      {(answer.status === "success" || isPrediction) && <div className="duo">
        <section className="neon neon-cyan">
          <h3>{isPrediction ? "Prédiction générée" : "Résultat"}</h3>
          {isPrediction ? <PredictionAnswer result={answer.prediction} compact /> : <SqlResult answer={answer} />}
        </section>
        <section className="neon neon-violet">
          {isPrediction ? <><h3>Modèles comparés</h3><ModelsBlock result={answer.prediction} /></>
            : <><h3>Requête SQL générée <small>PostgreSQL</small></h3><SqlBlock sql={answer.sql} /></>}
        </section>
      </div>}
    </div>}

    <section className="shortcuts" aria-label="Raccourcis">
      <h3>Analyses et prédictions prêtes à l'emploi</h3>
      <div className="shortcut-grid">
        {SHORTCUTS.filter((sc) => !sc.task || perms.predictions[sc.task]).map((sc) => <button key={sc.title} type="button" className={"shortcut " + sc.tone} disabled={asking}
          onClick={() => { setQuestion(sc.question); ask(null, sc.question); }}>
          <strong>{sc.title}</strong><span>{sc.detail}</span></button>)}
      </div>
    </section>
  </>;
}

const SHORTCUTS = [
  { title: "Probabilité d'achat", detail: "Session de 8 vues avec 1 ajout au panier", tone: "t-orange", task: "session_purchase",
    question: "Quelle est la probabilité qu'une session avec 8 vues et 1 ajout au panier se termine par un achat ?" },
  { title: "Prévision des ventes", detail: "Chiffre d'affaires des 7 prochains jours", tone: "t-violet", task: "sales_forecast",
    question: "Prévois le chiffre d'affaires des 7 prochains jours" },
  { title: "Prévision électronique", detail: "Famille electronics sur 14 jours", tone: "t-cyan", task: "sales_forecast",
    question: "Prévois les ventes de l'électronique pour les 14 prochains jours" },
  { title: "Top 10 des marques", detail: "Marques qui génèrent le plus de chiffre d'affaires", tone: "t-green",
    question: "Quelles sont les 10 marques qui génèrent le plus de chiffre d'affaires ?" },
];

function SqlBlock({ sql }) {
  const [copied, setCopied] = useState(false);
  const pretty = (sql || "").includes("\n") ? sql
    : (sql || "").replace(/\s+(FROM|WHERE|GROUP BY|ORDER BY|HAVING|LIMIT|LEFT JOIN|JOIN)\s+/gi, "\n$1 ").replace(/\s+(AND|OR)\s+/g, "\n  $1 ");
  const lines = pretty.split("\n");
  return <div className="sql">
    <ol>{lines.map((line, i) => <li key={i}><code>{line || " "}</code></li>)}</ol>
    <button type="button" className="ghost" onClick={() => { navigator.clipboard?.writeText(sql); setCopied(true); setTimeout(() => setCopied(false), 1500); }}>
      {copied ? "Copiée" : "Copier la requête"}</button>
  </div>;
}

function ModelsBlock({ result }) {
  return result.task === "classification"
    ? <ClassificationTable models={result.models} best={result.model} />
    : <RegressionTable models={result.models} best={result.model} />;
}

function Schema({ token, onUnauthorized }) {
  const [tables, setTables] = useState([]);
  const [selected, setSelected] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    request("/api/schema", { headers: { Authorization: "Bearer " + token } })
      .then(({ tables }) => { setTables(tables); setSelected(tables[0]?.name ?? ""); })
      .catch((e) => { if (e.status === 401) onUnauthorized(); setError(e.message); })
      .finally(() => setLoading(false));
  }, [token]);
  if (loading) return <p className="muted">Lecture du schéma…</p>;
  if (error) return <p className="notice error" role="alert">{error}</p>;
  const table = tables.find((t) => t.name === selected);
  return <div className="schema">
    <nav className="schema-list" aria-label="Tables et vues">
      {tables.map((t) => <button key={t.name} aria-pressed={t.name === selected} onClick={() => setSelected(t.name)}>
        <span>{t.name}</span><small>{t.kind === "Table" ? "table" : "vue"}</small></button>)}
    </nav>
    {table && <section className="panel">
      <h2 className="mono-title">{table.schema}.{table.name}</h2>
      {table.description && <p className="lead">{table.description}</p>}
      <div className="table-wrap"><table aria-label="Colonnes">
        <thead><tr><th>Colonne</th><th>Type</th><th>Peut être vide</th><th>Description</th></tr></thead>
        <tbody>{table.columns.map((c) => <tr key={c.name}><th scope="row" className="mono">{c.name}</th><td>{c.type}</td>
          <td>{c.nullable ? "Oui" : "Non"}</td><td>{c.description}</td></tr>)}</tbody>
      </table></div>
      {table.constraints.length > 0 && <><h3>Clés et relations</h3>
        <ul className="keys">{table.constraints.map((k) => <li key={k.name}><code>{k.definition}</code></li>)}</ul></>}
    </section>}
  </div>;
}

const VIEWS = {
  assistant: { title: "Agent IA", intro: "Posez une question en français : QueryMind écrit la requête SQL, la vérifie et l'exécute en lecture seule sur les 110 millions d'événements de la boutique." },
  predictions: { title: "Prédictions", intro: "Probabilité d'achat d'une session et prévision du chiffre d'affaires, avec la comparaison des quatre modèles testés pour chaque tâche." },
  admin: { title: "Administration", intro: "Connexion à la base, comptes et profils, droits par table et activation des modules du domaine." },
  schema: { title: "Schéma de la base", intro: "Les tables et vues de la base REES46 (octobre et novembre 2019) que le modèle a le droit de lire." },
};

function Login({ onToken }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function signIn(event) {
    event.preventDefault();
    const form = event.currentTarget;
    setBusy(true); setError("");
    try {
      const session = await request("/api/auth/login", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(Object.fromEntries(new FormData(form))),
      });
      onToken(session.access_token);
    } catch (e) { setError(e.status === 401 ? "Identifiant ou mot de passe incorrect." : e.message); }
    finally { setBusy(false); }
  }
  return <main className="login">
    <section className="login-brand">
      <div className="brand"><span className="brand-mark" aria-hidden="true">Q</span>QueryMind AI</div>
      <h1>Vos données e‑commerce, en langage naturel.</h1>
      <ul className="facts">
        <li><strong>109 950 743</strong> événements de navigation et d'achat</li>
        <li><strong>Qwen 2.5 Coder</strong> exécuté sur votre poste, sans envoi de données</li>
        <li><strong>Lecture seule</strong> chaque requête est vérifiée avant d'être exécutée</li>
        <li><strong>Trois profils</strong> administrateur, analyste et utilisateur métier, chacun avec ses droits</li>
      </ul>
    </section>
    <section className="login-form">
      <form onSubmit={signIn}>
        <h2>Connexion</h2>
        <label>Identifiant<input name="username" autoComplete="username" required maxLength={128} autoFocus /></label>
        <label>Mot de passe<input name="password" type="password" autoComplete="current-password" required maxLength={256} /></label>
        {error && <p className="notice error" role="alert">{error}</p>}
        <button className="primary" disabled={busy}>{busy ? "Connexion…" : "Se connecter"}</button>
      </form>
    </section>
  </main>;
}

const DOMAINS = [
  { title: "Ventes et chiffre d'affaires", question: "Quel est le chiffre d'affaires par jour ?" },
  { title: "Marques et produits", question: "Quelles sont les 10 marques qui vendent le plus ?" },
  { title: "Familles de produits", question: "Quel est le chiffre d'affaires par famille de produits ?" },
  { title: "Clients", question: "Combien de clients n'ont jamais acheté ?", needs: "user_features" },
  { title: "Panier moyen", question: "Quel est le panier moyen ?" },
  { title: "Conversion", question: "Quel est le taux de conversion des vues en achats par jour ?" },
];

function App() {
  const [token, setToken] = useState(null);
  const [perms, setPerms] = useState(null);
  const [view, setView] = useState("assistant");
  const [model, setModel] = useState({ state: "loading" });
  const [preset, setPreset] = useState(null);
  const signOut = () => { setToken(null); setPerms(null); };

  useEffect(() => {
    if (!token) return;
    request("/api/me", { headers: { Authorization: "Bearer " + token } }).then(setPerms).catch(signOut);
  }, [token]);

  if (!token) return <Login onToken={(t) => { setToken(t); setView("assistant"); }} />;
  if (!perms) return <p className="muted" style={{ padding: 40 }}>Chargement du profil…</p>;

  const canPredict = Object.values(perms.predictions).some(Boolean);
  const visible = Object.entries(VIEWS).filter(([key]) =>
    key === "admin" ? perms.can_admin : key === "predictions" ? canPredict : true);

  return <div className="shell">
    <aside className="sidebar">
      <div className="brand"><span className="brand-mark" aria-hidden="true">Q</span><span className="brand-text">QueryMind AI<small>Agent IA prédictif e&#8209;commerce</small></span></div>
      <nav aria-label="Espaces">
        <p className="nav-title">Espaces</p>
        {visible.map(([key, v]) => <button key={key} aria-current={view === key ? "page" : undefined}
          onClick={() => setView(key)}>{v.title}</button>)}
      </nav>
      <nav aria-label="Questions par domaine">
        <p className="nav-title">Questions par domaine</p>
        {DOMAINS.filter((d) => !d.needs || perms.tables.includes(d.needs)).map((d) => <button key={d.title} className="domain" onClick={() => { setView("assistant"); setPreset({ text: d.question, at: Date.now() }); }}>{d.title}</button>)}
      </nav>
      <div className={"profile r-" + perms.role}><span>{perms.username}</span><strong>{perms.role_label}</strong></div>
      <div className={"model-pill " + model.state} role="status">
        <span className="dot" aria-hidden="true" />
        <div><strong>{model.state === "ready" ? "Modèle prêt" : model.state === "error" ? "Modèle indisponible" : "Chargement du modèle…"}</strong>
          <small>{model.state === "ready" ? model.name : model.state === "error" ? model.name : "2 à 5 minutes la première fois"}</small></div>
      </div>
      <button className="signout" onClick={signOut}>Se déconnecter</button>
    </aside>
    <main className="content">
      {view !== "assistant" && <header className="page-head">
        <h1>{VIEWS[view].title}</h1>
        <p>{VIEWS[view].intro}</p>
      </header>}
      <div hidden={view !== "assistant"}><Assistant token={token} onUnauthorized={signOut} onModel={setModel} preset={preset} perms={perms} /></div>
      {view === "predictions" && <Predictions token={token} onUnauthorized={signOut} perms={perms} />}
      {view === "admin" && perms.can_admin && <Admin token={token} onUnauthorized={signOut} />}
      {view === "schema" && <Schema token={token} onUnauthorized={signOut} />}
    </main>
  </div>;
}

createRoot(document.getElementById("root")).render(<App />);

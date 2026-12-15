import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";

async function request(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = body?.detail;
    const message = typeof detail === "string" ? detail
      : typeof detail?.message === "string" ? detail.message
      : "Service indisponible.";
    throw Object.assign(new Error(message), { status: response.status });
  }
  return response.json();
}

const EXAMPLES = [
  "Quel est le chiffre d'affaires total ?",
  "Quelles sont les 10 marques qui vendent le plus ?",
  "Quel jour a eu le plus d'achats ?",
  "Quel est le panier moyen ?",
  "Combien de clients n'ont jamais acheté ?",
];

function columnLabel(name) {
  return /^_col_\d+$/.test(name) ? "Valeur" : name;
}

function formatCell(value) {
  if (value === null || value === undefined) return "—";
  if (typeof value === "number") return value.toLocaleString("fr-FR");
  if (typeof value === "string" && /^-?\d+(\.\d+)?$/.test(value)) {
    return Number(value).toLocaleString("fr-FR", { maximumFractionDigits: 2 });
  }
  return String(value);
}

function Assistant({ token, onUnauthorized }) {
  const [question, setQuestion] = useState("");
  const [asking, setAsking] = useState(false);
  const [answer, setAnswer] = useState(null);
  const [error, setError] = useState("");
  const [model, setModel] = useState({ state: "loading", name: "" });

  useEffect(() => {
    const controller = new AbortController();
    setModel({ state: "loading", name: "" });
    request("/api/assistant/warm-up", {
      method: "POST",
      headers: { Authorization: "Bearer " + token },
      signal: controller.signal,
    }).then(({ model }) => {
      if (!controller.signal.aborted) setModel({ state: "ready", name: model });
    }).catch((error) => {
      if (controller.signal.aborted) return;
      if (error.status === 401) onUnauthorized();
      setModel({ state: "error", name: error.message });
    });
    return () => controller.abort();
  }, [token]);

  async function ask(event) {
    event.preventDefault();
    if (!question.trim()) return;
    setAsking(true);
    setError("");
    setAnswer(null);
    try {
      const result = await request("/api/queries/ask", {
        method: "POST",
        headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
        body: JSON.stringify({ question }),
      });
      setAnswer(result);
    } catch (error) {
      if (error.status === 401) onUnauthorized();
      setError(error.message);
    } finally {
      setAsking(false);
    }
  }

  return <section className="assistant">
    <p className="muted model-status" role="status">
      {model.state === "loading" && "Préparation du modèle (la première fois, cela peut prendre quelques minutes)…"}
      {model.state === "ready" && "Modèle prêt : " + model.name}
      {model.state === "error" && "Modèle indisponible : " + model.name}
    </p>

    <form onSubmit={ask} className="ask">
      <label>Votre question
        <textarea value={question} onChange={(event) => setQuestion(event.target.value)}
          rows={2} maxLength={500} required
          placeholder="Ex. : Quel est le chiffre d'affaires par mois ?"
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              event.currentTarget.form.requestSubmit();
            }
          }} />
      </label>
      <div className="examples">
        {EXAMPLES.map((example) => <button type="button" key={example} className="chip"
          disabled={asking} onClick={() => setQuestion(example)}>{example}</button>)}
      </div>
      <button disabled={asking || !question.trim()}>{asking ? "Analyse en cours…" : "Demander"}</button>
    </form>

    {asking && <p role="status" className="muted">Le modèle écrit la requête SQL puis l'exécute sur la base (environ une minute)…</p>}
    {error && <p role="alert">{error}</p>}

    {answer && <div className="answer">
      {answer.status === "unanswerable" && <p role="alert">
        Cette question ne peut pas être traitée : elle sort du périmètre de la base ou demande une modification des données.
      </p>}

      {answer.status === "error" && <p role="alert">
        Le modèle n'a pas réussi à écrire une requête valide ({answer.error}). Essayez de reformuler la question.
      </p>}

      {answer.status === "success" && <>
        <p className="muted">
          {answer.row_count} ligne{answer.row_count > 1 ? "s" : ""} · {Math.round(answer.execution_time_ms)} ms
          {answer.attempts.length > 1 && " · requête corrigée automatiquement"}
        </p>
        <div className="scroll">
          <table aria-label="Résultat">
            <thead><tr>{answer.columns.map((column, index) =>
              <th key={index}>{columnLabel(column)}</th>)}</tr></thead>
            <tbody>{answer.rows.map((row, rowIndex) => <tr key={rowIndex}>
              {row.map((value, index) => <td key={index}>{formatCell(value)}</td>)}
            </tr>)}</tbody>
          </table>
        </div>
      </>}

      {answer.sql && <details>
        <summary>Requête SQL générée</summary>
        <pre><code>{answer.sql}</code></pre>
      </details>}
    </div>}
  </section>;
}

function App() {
  const [token, setToken] = useState(null);
  const [view, setView] = useState("assistant");
  const [tables, setTables] = useState([]);
  const [selected, setSelected] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [loadingSchema, setLoadingSchema] = useState(false);
  const [signingIn, setSigningIn] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    setLoadingSchema(true);
    setError("");
    request("/api/schema", {
      headers: { Authorization: "Bearer " + token },
      signal: controller.signal,
    }).then(({ tables }) => {
      if (controller.signal.aborted) return;
      setTables(tables);
      setSelected(tables[0]?.name ?? "");
    }).catch((error) => {
      if (controller.signal.aborted) return;
      if (error.status === 401) setToken(null);
      setError(error.message);
    }).finally(() => {
      if (!controller.signal.aborted) setLoadingSchema(false);
    });
    return () => controller.abort();
  }, [token, attempt]);

  async function signIn(event) {
    event.preventDefault();
    const form = event.currentTarget;
    setSigningIn(true);
    setError("");
    try {
      const values = Object.fromEntries(new FormData(form));
      const session = await request("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(values),
      });
      form.reset();
      setToken(session.access_token);
    } catch (error) {
      setError(error.message);
    } finally {
      setSigningIn(false);
    }
  }

  function signOut() {
    setToken(null);
    setTables([]);
    setError("");
  }

  const table = tables.find(({ name }) => name === selected);
  return <>
    <header>
      <strong>QueryMind AI</strong>
      {token && <button className="secondary" onClick={signOut}>Déconnexion</button>}
    </header>
    {!token ? <main className="login">
      <h1>Connexion</h1>
      <form onSubmit={signIn}>
        <label>Identifiant<input name="username" autoComplete="username" required maxLength={128} /></label>
        <label>Mot de passe<input name="password" type="password" autoComplete="current-password" required maxLength={256} /></label>
        {error && <p role="alert">{error}</p>}
        <button disabled={signingIn}>{signingIn ? "Connexion…" : "Se connecter"}</button>
      </form>
    </main> : <main className="workspace">
      <div className="tabs" role="tablist">
        <button role="tab" aria-selected={view === "assistant"} onClick={() => setView("assistant")}>Poser une question</button>
        <button role="tab" aria-selected={view === "schema"} onClick={() => setView("schema")}>Schéma de la base</button>
      </div>

      <div hidden={view !== "assistant"}>
        <h1>Interroger la base REES46</h1>
        <Assistant token={token} onUnauthorized={signOut} />
      </div>

      <div hidden={view !== "schema"}>
        <h1>Schéma REES46</h1>
        {loadingSchema ? <p role="status">Lecture du schéma…</p> :
          error ? <div><p role="alert">{error}</p><button onClick={() => setAttempt(attempt + 1)}>Réessayer</button></div> :
          tables.length === 0 ? <p>Aucune table lisible. Vérifie que le schéma REES46 est initialisé.</p> :
          <div className="explorer">
            <nav aria-label="Tables et vues">
              {tables.map((item) => <button key={item.name} aria-pressed={item.name === selected}
                onClick={() => setSelected(item.name)}>{item.name}</button>)}
            </nav>
            {table && <section className="details">
              <h2>{table.schema}.{table.name}</h2>
              <p className="muted">{table.kind}</p>
              {table.description && <p>{table.description}</p>}
              <div className="scroll">
                <table aria-label="Colonnes">
                  <thead><tr><th>Colonne</th><th>Type</th><th>NULL accepté</th><th>Description</th></tr></thead>
                  <tbody>{table.columns.map((column) => <tr key={column.name}>
                    <th scope="row">{column.name}</th><td>{column.type}</td>
                    <td>{column.nullable ? "Oui" : "Non"}</td><td>{column.description}</td>
                  </tr>)}</tbody>
                </table>
              </div>
              {table.constraints.length > 0 && <>
                <h3>Clés et relations</h3>
                <ul>{table.constraints.map((key) => <li key={key.name}><code>{key.definition}</code></li>)}</ul>
              </>}
            </section>}
          </div>}
      </div>
    </main>}
  </>;
}

createRoot(document.getElementById("root")).render(<App />);

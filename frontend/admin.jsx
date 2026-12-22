import React, { useEffect, useState } from "react";

const TABLE_INFO = {
  brands: "Marques", categories: "Catégories", products: "Produits", users: "Clients (individuels)",
  sessions: "Visites (individuelles)", events: "Événements bruts", orders: "Commandes",
  daily_sales: "Ventes journalières", user_features: "Profils clients (RFM)",
};

/** Espace Administrateur : connexion, comptes, droits par table, modules. */
export function Admin({ token, onUnauthorized }) {
  const [data, setData] = useState(null);
  const [policy, setPolicy] = useState(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const headers = { Authorization: "Bearer " + token, "Content-Type": "application/json" };

  useEffect(() => {
    fetch("/api/admin/overview", { headers }).then(async (r) => {
      if (r.status === 401) return onUnauthorized();
      const body = await r.json();
      if (!r.ok) throw new Error(body.detail || "Erreur");
      setData(body); setPolicy(body.policy);
    }).catch((e) => setError(e.message));
  }, [token]);

  if (error) return <p className="notice error" role="alert">{error}</p>;
  if (!data) return <p className="muted">Chargement…</p>;

  const toggleTable = (role, table) => {
    const current = new Set(policy.tables[role]);
    current.has(table) ? current.delete(table) : current.add(table);
    setPolicy({ ...policy, tables: { ...policy.tables, [role]: [...current] } });
    setMessage("");
  };
  const toggleModule = (key) => { setPolicy({ ...policy, modules: { ...policy.modules, [key]: !policy.modules[key] } }); setMessage(""); };

  async function save() {
    const r = await fetch("/api/admin/policy", { method: "PUT", headers, body: JSON.stringify(policy) });
    const body = await r.json();
    if (r.ok) { setPolicy(body); setMessage("Droits enregistrés. Ils s'appliquent dès la prochaine requête de chaque utilisateur."); }
    else setMessage(body.detail || "Erreur à l'enregistrement.");
  }

  const c = data.connection;
  return <div className="admin">
    <div className="duo">
      <section className="neon neon-cyan">
        <h3>Connexion à la base</h3>
        <dl className="facts-grid">
          <dt>État</dt><dd><span className={"status " + (c.status === "connectée" ? "ok" : "ko")}>{c.status}</span></dd>
          <dt>Serveur</dt><dd className="mono">{c.host}:{c.port}</dd>
          <dt>Base</dt><dd className="mono">{c.database}</dd>
          <dt>Compte</dt><dd className="mono">{c.user}</dd>
          <dt>Lecture seule</dt><dd>{c.read_only === null ? "—" : c.read_only ? "Oui (transactions en lecture seule)" : "Non"}</dd>
        </dl>
      </section>
      <section className="neon neon-violet">
        <h3>Comptes et profils</h3>
        <div className="table-wrap"><table>
          <thead><tr><th>Identifiant</th><th>Profil</th><th>Rôle dans la plateforme</th></tr></thead>
          <tbody>{data.users.map((u) => <tr key={u.username}><th scope="row" className="mono">{u.username}</th>
            <td><span className={"role-badge r-" + u.role}>{u.role_label}</span></td><td>{u.description}</td></tr>)}</tbody>
        </table></div>
      </section>
    </div>

    <section className="card">
      <h2>Droits par table</h2>
      <p className="muted">L'administrateur voit toutes les tables. Décochez une table pour qu'un profil ne puisse plus l'interroger, même en langage naturel.</p>
      <div className="table-wrap"><table className="rights">
        <thead><tr><th>Table</th><th>Contenu</th><th>Analyste</th><th>Utilisateur métier</th></tr></thead>
        <tbody>{data.tables.map((t) => <tr key={t}>
          <th scope="row" className="mono">{t}</th><td>{TABLE_INFO[t]}</td>
          {["analyst", "business"].map((role) => <td key={role}>
            <label className="check"><input type="checkbox" checked={policy.tables[role].includes(t)} onChange={() => toggleTable(role, t)} />
              <span className="sr-only">{t} pour {role}</span></label></td>)}
        </tr>)}</tbody>
      </table></div>
    </section>

    <section className="card">
      <h2>Modules du domaine e&#8209;commerce</h2>
      <label className="switch"><input type="checkbox" checked={policy.modules.ecommerce_predictions} onChange={() => toggleModule("ecommerce_predictions")} />
        <span><strong>Prédictions e&#8209;commerce</strong> Probabilité d'achat d'une session et prévision du chiffre d'affaires</span></label>
      <label className="switch"><input type="checkbox" checked={policy.modules.business_predictions} onChange={() => toggleModule("business_predictions")} />
        <span><strong>Prédictions pour les utilisateurs métier</strong> Uniquement les modèles validés par un analyste</span></label>
      <div className="save-row">
        <button className="cta" onClick={save}>Enregistrer les droits</button>
        {message && <p className="muted" role="status">{message}</p>}
      </div>
    </section>
  </div>;
}

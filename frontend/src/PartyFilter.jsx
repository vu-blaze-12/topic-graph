import { useState } from "react";
import { GROUP_NAME, UNCLEAR, actorChoices } from "./api.js";
import { Glyph } from "./shapes.jsx";

const GROUPS = ["A", "B", "I", "M", "U"];

/** The party filter in the navigation, which lets the user choose whose statements every view shows. */
export default function PartyFilter({ data, parties, onParties }) {
  const [open, setOpen] = useState(false);
  const choices = actorChoices(data);
  const shown = new Set(parties || choices.map((a) => a.id));
  const P = data.parties;
  const actorName = (id) => (id === UNCLEAR ? "Whose view is unclear" : id === "other_actor" ? "Unnamed actor" : data.actors[id]?.name || id);
  const groupName = (g) => (g === "A" || g === "B" ? `Side ${g}` : g === "U" ? "Unclear" : GROUP_NAME[g]);
  const apply = (next) => onParties(next.size === choices.length ? null : [...next]);
  const toggle = (id) => {
    const next = new Set(shown);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    if (next.size) apply(next);
  };
  const bothParties = choices.filter((a) => a.id === P.A || a.id === P.B).map((a) => a.id);

  return (
    <section className="party-filter" aria-label="Party filter">
      <div className="pf-head">
        <h3 className="side-title">Parties</h3>
        <span className="muted small">{parties ? `${shown.size} of ${choices.length} shown` : "All shown"}</span>
        <button type="button" className="ghost small" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
          {open ? "Done" : "Choose"}
        </button>
      </div>
      {parties && !open && (
        <p className="pf-summary small">
          {choices.filter((a) => shown.has(a.id)).map((a) => actorName(a.id)).join(", ")}
          {" "}<button type="button" className="linkish small" onClick={() => onParties(null)}>Show all</button>
        </p>
      )}
      {open && (
        <div className="pf-body">
          <div className="pf-quick">
            {bothParties.length === 2 && (
              <button type="button" className="ghost small" onClick={() => onParties(bothParties)}>Only the two parties</button>
            )}
            <button type="button" className="ghost small" onClick={() => onParties(null)}>All</button>
          </div>
          {GROUPS.map((g) => {
            const members = choices.filter((a) => a.group === g);
            if (!members.length) return null;
            return (
              <fieldset key={g} className="pf-group">
                <legend>{groupName(g)}</legend>
                {members.map((a) => {
                  const on = shown.has(a.id);
                  return (
                    <label key={a.id} className="pf-actor">
                      <input type="checkbox" checked={on} disabled={on && shown.size === 1} onChange={() => toggle(a.id)} />
                      {g !== "U" && <Glyph side={g} />}
                      <span className="pf-name">{actorName(a.id)}</span>
                      <span className="count">{a.n}</span>
                    </label>
                  );
                })}
              </fieldset>
            );
          })}
        </div>
      )}
    </section>
  );
}

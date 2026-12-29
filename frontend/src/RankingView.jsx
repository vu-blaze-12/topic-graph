import { useMemo, useState } from "react";
import { TIER_NAMES, cleanDocName } from "./api.js";
import FailedCalls from "./FailedCalls.jsx";
import TopicChoice from "./TopicChoice.jsx";

const LABEL_NAMES = {
  conflict: "conflict",
  different_preference: "different preference",
  agreement: "agreement",
  unrelated: "unrelated",
  unclear: "unclear",
};

function Statement({ u, data, onOpenUnit, note, children }) {
  const doc = data.documents.find((d) => d.id === u.doc);
  return (
    <li className="rank-stmt">
      <button type="button" className="linkish" onClick={() => onOpenUnit(u.doc, { start: u.start, end: u.end })}>{u.text}</button>
      <div className="muted small">
        {u.types.join(", ")} · {cleanDocName(doc?.name || u.doc)}{u.descriptor ? ` · ${u.descriptor}` : ""}{note ? ` · ${note}` : ""}
      </div>
      {children}
    </li>
  );
}

const SHORT_QUOTE = 140;

function shortQuote(text) {
  return text.length > SHORT_QUOTE ? `${text.slice(0, SHORT_QUOTE).trimEnd()}...` : text;
}

function evidenceCounts(links) {
  const supports = links.filter((x) => x.label === "supports").length;
  const contradicts = links.length - supports;
  return [supports && `${supports} supporting`, contradicts && `${contradicts} contradicting`].filter(Boolean).join(", ");
}

function TiedEvidence({ u, link, data, onOpenUnit, name }) {
  const target = data.unitById.get(link.party);
  return (
    <Statement u={u} data={data} onOpenUnit={onOpenUnit} note={u.placed_by === "model" ? "added by the model's review" : ""}>
      <div className="tied small">
        <span className={`rank-label label-${link.label}`}>{link.label}</span> {name(target.side)}: "{shortQuote(target.text)}"
      </div>
    </Statement>
  );
}

function TopicDetail({ topic, data, links, us, onOpenUnit }) {
  const them = us === "A" ? "B" : "A";
  const units = topic.units.map((id) => data.unitById.get(id));
  const party = (side) => units.filter((u) => u.role === "party" && u.side === side);
  const evidence = units.filter((u) => u.role === "evidence");
  const byModel = evidence.filter((u) => u.placed_by === "model").length;
  const tieOf = new Map((data.evidence_links || []).map((x) => [x.evidence, x]));
  const tied = evidence.filter((u) => tieOf.has(u.id));
  const untied = evidence.filter((u) => !tieOf.has(u.id));
  const tiesTo = (u) => tied.map((e) => tieOf.get(e.id)).filter((x) => x.party === u.id);
  const inside = new Set(topic.units);
  const shown = links.filter((x) => inside.has(x.a) && inside.has(x.b) && x.label !== "unrelated");
  const name = (side) => data.actors[data.parties[side]]?.name || side;
  return (
    <div className="rank-detail">
      <div className="rank-columns">
        {[us, them].map((side) => (
          <div key={side}>
            <h4>{name(side)} ({party(side).length})</h4>
            <ul className="rank-list">
              {party(side).map((u) => <Statement key={u.id} u={u} data={data} onOpenUnit={onOpenUnit} note={evidenceCounts(tiesTo(u)) && `evidence: ${evidenceCounts(tiesTo(u))}`} />)}
            </ul>
          </div>
        ))}
      </div>
      <h4>Labeled pairs in this topic ({shown.length})</h4>
      {shown.length === 0 && <p className="muted small">No conflict, preference or agreement between the two parties here.</p>}
      <ul className="rank-list">
        {shown.map((x) => (
          <li key={x.id} className="rank-link">
            <span className={`rank-label label-${x.label}`}>{LABEL_NAMES[x.label]}</span>
            <span>{data.unitById.get(x.a).text}</span>
            <span className="muted">↔</span>
            <span>{data.unitById.get(x.b).text}</span>
          </li>
        ))}
      </ul>
      <h4>Evidence that supports or contradicts a party statement ({tied.length})</h4>
      {tied.length === 0 && <p className="muted small">No evidence here bears on a single party statement.</p>}
      <ul className="rank-list">
        {tied.map((u) => <TiedEvidence key={u.id} u={u} link={tieOf.get(u.id)} data={data} onOpenUnit={onOpenUnit} name={name} />)}
      </ul>
      <details>
        <summary>
          Other evidence from third parties ({untied.length}{byModel > 0 ? `, of all evidence ${byModel} added by the model's review` : ""})
        </summary>
        <ul className="rank-list">
          {untied.map((u) => (
            <Statement key={u.id} u={u} data={data} onOpenUnit={onOpenUnit} note={u.placed_by === "model" ? "added by the model's review" : ""} />
          ))}
        </ul>
      </details>
    </div>
  );
}

const BACKGROUND_SHOWN = 100;

function backgroundReason(u, reviewed) {
  if (u.duplicate_of) return "duplicate";
  if (u.type_status !== "ok") return "type unclear";
  return reviewed ? "close to no topic, and the review placed it in none" : "close to no topic";
}

function Background({ data, onOpenUnit }) {
  const [query, setQuery] = useState("");
  const all = (data.background || []).map((id) => data.unitById.get(id)).filter(Boolean);
  const partyFirst = [...all].sort((a, b) => (["A", "B"].includes(b.side) ? 1 : 0) - (["A", "B"].includes(a.side) ? 1 : 0));
  const q = query.trim().toLowerCase();
  const matches = q ? partyFirst.filter((u) => u.text.toLowerCase().includes(q) || (u.descriptor || "").toLowerCase().includes(q)) : partyFirst;
  const name = (side) => data.actors[data.parties[side]]?.name || side;
  return (
    <details className="rank-background">
      <summary>Background ({all.length})</summary>
      <input type="search" className="rank-search" placeholder="Search background" aria-label="Search background" value={query} onChange={(e) => setQuery(e.target.value)} />
      <p className="muted small">{matches.length} of {all.length}{matches.length > BACKGROUND_SHOWN ? `, first ${BACKGROUND_SHOWN} shown` : ""}</p>
      <ul className="rank-list">
        {matches.slice(0, BACKGROUND_SHOWN).map((u) => (
          <Statement key={u.id} u={u} data={data} onOpenUnit={onOpenUnit} note={`${backgroundReason(u, data.selection?.reviewed > 0)}${["A", "B"].includes(u.side) ? `, statement of ${name(u.side)}` : ""}`} />
        ))}
      </ul>
    </details>
  );
}

/** The topics ranked by tier from the chosen party's perspective, with their statements, labeled pairs, and evidence. */
export default function RankingView({ caseData, onOpenUnit, us, onUs }) {
  const [open, setOpen] = useState(null);
  const data = useMemo(() => ({ ...caseData, unitById: new Map(caseData.units.map((u) => [u.id, u])) }), [caseData]);
  const links = data.links || [];
  const topics = data.topics.filter((t) => !t.no_topic && t.rank?.[us]).sort((a, b) => a.rank[us].position - b.rank[us].position);
  const noTopic = data.topics.find((t) => t.no_topic);
  const name = (side) => data.actors[data.parties[side]]?.name || side;

  if (!data.selection || !data.selection.chosen) {
    return <p className="muted">This case was built without the relations-first pipeline. Rerun it with issues.mode relations_first.</p>;
  }
  const sideCount = (t, side) => t.units.filter((id) => { const u = data.unitById.get(id); return u.role === "party" && u.side === side; }).length;
  return (
    <div className="ranking">
      <div className="rank-head">
        <h2>Ranked topics</h2>
        <div className="segmented small-seg" role="tablist" aria-label="Perspective">
          {["A", "B"].map((side) => (
            <button key={side} type="button" role="tab" aria-selected={us === side} className={us === side ? "on" : ""} onClick={() => onUs(side)}>
              We are {name(side)}
            </button>
          ))}
        </div>
      </div>
      <FailedCalls problems={data.problems} />
      <TopicChoice selection={data.selection} />
      <table className="rank-table">
        <thead>
          <tr><th>#</th><th>Tier</th><th>Topic</th><th>Why</th><th>{name("A")}</th><th>{name("B")}</th></tr>
        </thead>
        <tbody>
          {topics.map((t) => {
            const r = t.rank[us];
            return [
              <tr key={t.id} className={`rank-row ${open === t.id ? "open" : ""}`} onClick={() => setOpen(open === t.id ? null : t.id)}>
                <td>{r.position}</td>
                <td><span className={`tier tier-${r.tier}`} title={TIER_NAMES[r.tier]}>{r.tier}</span> <span className="small">{TIER_NAMES[r.tier]}</span></td>
                <td>
                  <strong>{t.name}</strong>
                </td>
                <td className="small">{r.reason}</td>
                <td>{sideCount(t, "A")}</td>
                <td>{sideCount(t, "B")}</td>
              </tr>,
              open === t.id && (
                <tr key={`${t.id}-detail`} className="rank-detail-row">
                  <td colSpan={6}><TopicDetail topic={t} data={data} links={links} us={us} onOpenUnit={onOpenUnit} /></td>
                </tr>
              ),
            ];
          })}
        </tbody>
      </table>
      {noTopic?.units.length > 0 && (
        <details>
          <summary>Party statements in no topic ({noTopic.units.length})</summary>
          <ul className="rank-list">
            {noTopic.units.map((id) => {
              const u = data.unitById.get(id);
              return <Statement key={id} u={u} data={data} onOpenUnit={onOpenUnit} note={u.outlier ? "no link, and far from its topic" : "in a group below the minimum size"} />;
            })}
          </ul>
        </details>
      )}
      <Background data={data} onOpenUnit={onOpenUnit} />
    </div>
  );
}

import { useMemo } from "react";
import { LAYERS, cleanDocName, crossPartyStatus, isHidden, isReview } from "./api.js";
import { Glyph } from "./shapes.jsx";

function topicRow(model, t) {
  const us = t.units.map((id) => model.unitById.get(id)).filter(Boolean);
  const P = model.data.parties;
  const by = (actor, layer) => us.filter((u) => !isReview(u) && u.described_party === actor && u.types.includes(layer)).length;
  const counts = { A: LAYERS.map((l) => by(P.A, l.key)), B: LAYERS.map((l) => by(P.B, l.key)) };
  const docsBy = (actor, layer) => [...new Set(us.filter((u) => !isReview(u) && u.described_party === actor && u.types.includes(layer))
    .map((u) => cleanDocName(model.docById.get(u.doc).name)))];
  const docs = { A: LAYERS.map((l) => docsBy(P.A, l.key)), B: LAYERS.map((l) => docsBy(P.B, l.key)) };
  let rel = 0, und = 0;
  for (const u of us) {
    if (u.described_party !== P.A || isReview(u)) continue;
    for (const l of u.types) {
      const s = crossPartyStatus(model, u.id, l);
      rel += s.drawn.length;
      und += s.undecided.length;
    }
  }
  const context = us.filter((u) => u.described_party !== P.A && u.described_party !== P.B).length;
  const check = us.filter((u) => isReview(u) || u.flags.length > 0).length;
  return { t, counts, docs, rel, und, context, check };
}

/** The case summary with topics as rows, the two parties as columns, and counts per layer. */
export default function CaseGrid({ model, onOpenTopic, onProfile }) {
  const rows = useMemo(
    () => [...model.topics].sort((a, b) => b.units.length - a.units.length).map((t) => topicRow(model, t)),
    [model],
  );
  const P = model.data.parties;
  const name = (side) => model.actorName(P[side]);
  const sum = (side) => model.data.units.filter((u) => u.described_party === P[side]).length;
  const topicsWith = (side) => rows.filter((r) => r.counts[side].some((n) => n > 0)).length;
  const docsOf = (side) => new Set(model.data.units.filter((u) => u.described_party === P[side]).map((u) => u.doc)).size;
  const both = rows.filter((r) => r.counts.A.some((n) => n) && r.counts.B.some((n) => n)).length;

  const hidden = (side) => isHidden(model.data, P[side]);
  const PartyCells = ({ r, side }) => LAYERS.map((l, i) => {
    if (hidden(side)) return <td key={`${side}${l.key}`} className={`num side${side}`} title="Hidden by the party filter" />;
    const n = r.counts[side][i];
    return (
      <td key={`${side}${l.key}`} className={`num ${n ? "" : "gap"} side${side}`}
        title={n ? `From ${r.docs[side][i].length} document${r.docs[side][i].length === 1 ? "" : "s"}: ${r.docs[side][i].join(", ")}` : undefined}>
        {n ? (
          <button type="button" className="linkish" onClick={() => onOpenTopic(r.t.id, null, null, { layer: l.key, hub: `p:${side}` })}>{n}</button>
        ) : "–"}
      </td>
    );
  });

  return (
    <div className="grid-view">
      <p className="grid-intro">
        Negotiation between <strong>{name("A")}</strong> and <strong>{name("B")}</strong>.{" "}
        {model.data.documents.length} documents, {model.data.units.length} statements, {rows.length} topics.
      </p>
      <p className="grid-summary">
        <span><Glyph side="A" /> <button type="button" className="linkish" onClick={() => onProfile(P.A)}>{name("A")}</button>{`: ${sum("A")} statements in ${topicsWith("A")} topics, from ${docsOf("A")} documents`}</span>
        <span><Glyph side="B" /> <button type="button" className="linkish" onClick={() => onProfile(P.B)}>{name("B")}</button>{`: ${sum("B")} statements in ${topicsWith("B")} topics, from ${docsOf("B")} document${docsOf("B") === 1 ? "" : "s"}`}</span>
        <span>Both parties in {both} of {rows.length} topics</span>
      </p>
      <table className="case-grid">
        <thead>
          <tr>
            <th rowSpan={2} className="topic-col">Topic</th>
            <th colSpan={3} className="sideA"><button type="button" className="linkish" onClick={() => onProfile(P.A)}><Glyph side="A" /> {name("A")}</button>{hidden("A") && <span className="muted small"> hidden</span>}</th>
            <th colSpan={3} className="sideB"><button type="button" className="linkish" onClick={() => onProfile(P.B)}><Glyph side="B" /> {name("B")}</button>{hidden("B") && <span className="muted small"> hidden</span>}</th>
            <th rowSpan={2}>Context</th>
            <th rowSpan={2}>Relations</th>
            <th rowSpan={2}>Undecided</th>
            <th rowSpan={2}>To check</th>
          </tr>
          <tr>
            {["A", "B"].flatMap((s) => LAYERS.map((l) => <th key={s + l.key} className="sub">{l.name}</th>))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.t.id}>
              <th className="topic-col">
                <button type="button" className="linkish" onClick={() => onOpenTopic(r.t.id)}>{r.t.name}</button>
              </th>
              <PartyCells r={r} side="A" />
              <PartyCells r={r} side="B" />
              <td className="num">{r.context || "–"}</td>
              <td className="num">{r.rel || "–"}</td>
              <td className="num">{r.und || "–"}</td>
              <td className="num">{r.check || "–"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muted small">A dash means no statement in the documents, not that a party has no view.</p>
      {model.data.partyFilter && <p className="muted small">The party filter is on. Hidden parties have empty columns, and relations to hidden actors are not counted.</p>}
      {model.noTopic && (
        <p className="muted small">
          <button type="button" className="linkish" onClick={() => onOpenTopic(model.noTopic.id)}>
            {model.noTopic.units.length} statement{model.noTopic.units.length === 1 ? "" : "s"} fit no topic
          </button>{" "}and are not in this table.
        </p>
      )}
    </div>
  );
}

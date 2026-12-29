import { useMemo, useState } from "react";
import { cleanDocName, isReview, layerName, relationSummary, unclearReason } from "./api.js";
import { Glyph } from "./shapes.jsx";

function statementNotes(model, u) {
  if (isReview(u)) return unclearReason(u);
  return u.types.map((l) => {
    const summary = relationSummary(model, u, l);
    return summary ? `${layerName(l)}: ${summary}` : layerName(l);
  }).join(" · ");
}

/** Everything one actor states, by topic or by document. */
export default function ActorProfile({ model, actor, onOpenTopic, onOpenDocument, onBack }) {
  const [order, setOrder] = useState("topic");
  const units = useMemo(() => model.data.units.filter((u) => u.described_party === actor && u.topic), [model, actor]);
  const groups = useMemo(() => {
    const by = new Map();
    const keyOf = (u) => (order === "topic" ? u.topic : u.doc);
    for (const u of units) {
      if (!by.has(keyOf(u))) by.set(keyOf(u), []);
      by.get(keyOf(u)).push(u);
    }
    for (const list of by.values()) list.sort((a, b) => a.doc.localeCompare(b.doc) || a.start - b.start);
    const entries = [...by];
    return order === "topic" ? entries.sort((a, b) => b[1].length - a[1].length) : entries.sort((a, b) => a[0].localeCompare(b[0]));
  }, [units, order]);
  const nTopics = new Set(units.map((u) => u.topic)).size;
  const nDocs = new Set(units.map((u) => u.doc)).size;
  const nReported = units.filter((u) => u.is_report).length;
  const group = model.actorList.find((a) => a.id === actor)?.group;
  const hub = actor === model.data.parties.A ? "p:A" : actor === model.data.parties.B ? "p:B" : `actor:${actor}`;

  return (
    <div className="profile-view">
      <header className="profile-head">
        <button type="button" className="ghost back" aria-label="Back" onClick={onBack}>←</button>
        <h2>{group && <Glyph side={group} size={16} />} {model.actorName(actor)}</h2>
        <p className="muted">
          {units.length} statements in {nTopics} topics, from {nDocs} document{nDocs === 1 ? "" : "s"}
          {nReported ? ` · ${nReported} reported by others` : ""}
        </p>
        <div className="segmented small-seg" role="tablist" aria-label="Order">
          {[["topic", "By topic"], ["doc", "By document"]].map(([k, label]) => (
            <button key={k} type="button" role="tab" aria-selected={order === k} className={order === k ? "on" : ""} onClick={() => setOrder(k)}>{label}</button>
          ))}
        </div>
      </header>
      {groups.map(([key, us]) => (
        <section key={key} className="profile-topic">
          <h3>
            {order === "topic" ? (
              <button type="button" className="linkish" onClick={() => onOpenTopic(key, null, null, { hub })}>{model.topicById.get(key)?.name}</button>
            ) : (
              <button type="button" className="linkish" onClick={() => onOpenDocument(key, null)}>{cleanDocName(model.docById.get(key).name)}</button>
            )}{" "}
            <span className="count">{us.length}</span>
          </h3>
          <ul className="rows">
            {us.map((u) => (
              <li key={u.id}>
                <button type="button" className="row-btn" onClick={() => onOpenTopic(u.topic, { unitId: u.id, layer: model.homeLayer(u) })}>
                  <span className="row-text">{u.text}</span>
                  <span className="row-meta muted">
                    {order === "doc" ? `${model.topicById.get(u.topic)?.name} · ` : ""}{statementNotes(model, u)}
                    {u.flags.length > 0 ? ` · ⚑ ${u.flags.map((f) => f.kind.replace(/_/g, " ")).join(", ")}` : ""}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      ))}
      {groups.length === 0 && <p className="muted">No statements of this actor in the documents.</p>}
    </div>
  );
}

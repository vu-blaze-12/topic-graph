import { useMemo, useState } from "react";
import { SKIP_TEXT, layerName, unclearReason } from "./api.js";
import { Glyph } from "./shapes.jsx";

const GROUPS = [
  ["gap", "No statement of a party", "The other party says something on this topic and layer, this party does not in the documents. It may still have a view."],
  ["undecided", "Undecided pairs", "The model withheld a relation label for these two statements."],
  ["attribution", "Attribution to check", "It is not clear from the text who holds this view."],
  ["unclear", "Type or view unclear", "Not placed in a layer. Never compared with anything."],
  ["missed", "Possibly missed", "Skipped sentences with an obligation word, number, date, or negation.", true],
  ["fit", "Weak topic fit", "May belong to a different topic.", true],
];

function matches(it, topic, party, P) {
  if (topic && it.topic !== topic) return false;
  if (!party) return true;
  if (it.kind === "gap") return it.side === party;
  if (it.kind === "undecided") return true;
  if (it.kind === "missed") return false;
  return it.u.described_party === P[party];
}
const GAP_FOLD = 5;

/** What the tool is unsure about, as a list of items to check. */
export default function OpenQuestions({ model, checks, onCheck, onOpenTopic, onOpenDocument, topic, party, onFilter }) {
  const all = useMemo(() => model.openQuestions(), [model]);
  const items = all.filter((it) => matches(it, topic, party, model.data.parties));
  const topicsWithItems = [...new Set(all.map((it) => it.topic).filter(Boolean))]
    .map((id) => model.topicById.get(id)).filter(Boolean).sort((a, b) => a.name.localeCompare(b.name));
  const [showChecked, setShowChecked] = useState(false);
  const done = new Set(checks);
  const open = items.filter((it) => !done.has(it.key)).length;
  const P = model.data.parties;
  const topicName = (id) => model.topicById.get(id)?.name;

  const body = (it) => {
    if (it.kind === "gap") {
      return (
        <button type="button" className="linkish" onClick={() => onOpenTopic(it.topic, null, null, { layer: it.layer })}>
          <Glyph side={it.side} /> {model.actorName(P[it.side])}: no {layerName(it.layer).toLowerCase()} in “{topicName(it.topic)}”
          <span className="muted"> · the other party has {it.other}</span>
        </button>
      );
    }
    if (it.kind === "undecided") {
      return (
        <span className="q-pair">
          <button type="button" className="linkish" onClick={() => onOpenTopic(it.topic, { unitId: it.a.id, layer: it.layer })}>{it.a.text}</button>
          <span className="chip tone-unclear">undecided</span>
          <button type="button" className="linkish" onClick={() => onOpenTopic(it.topic, { unitId: it.b.id, layer: it.layer })}>{it.b.text}</button>
        </span>
      );
    }
    if (it.kind === "missed") {
      return (
        <button type="button" className="linkish" onClick={() => onOpenDocument(it.s.doc, { start: it.s.start, end: it.s.end })}>
          {it.text}<span className="muted"> · skipped as {SKIP_TEXT[it.s.skip_reason] || it.s.skip_reason}</span>
        </button>
      );
    }
    const note = it.kind === "unclear" ? unclearReason(it.u) : it.kind === "fit" ? topicName(it.topic) : model.actorName(it.u.described_party);
    return (
      <button type="button" className="linkish" onClick={() => onOpenTopic(it.topic, { unitId: it.u.id, layer: model.homeLayer(it.u) })}>
        {it.u.text}<span className="muted"> · {note}</span>
      </button>
    );
  };

  return (
    <div className="questions-view">
      <div className="q-filters">
        <label>
          Topic{" "}
          <select value={topic || ""} onChange={(e) => onFilter({ topic: e.target.value || null, party })}>
            <option value="">All topics</option>
            {topicsWithItems.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
          </select>
        </label>
        <div className="segmented small-seg" role="tablist" aria-label="Party">
          {[[null, "Both parties"], ["A", model.actorName(P.A)], ["B", model.actorName(P.B)]].map(([k, label]) => (
            <button key={k || "all"} type="button" role="tab" aria-selected={party === k} className={party === k ? "on" : ""}
              onClick={() => onFilter({ topic, party: k })}>
              {label}
            </button>
          ))}
        </div>
      </div>
      <p className="grid-summary">
        <span>{open} open of {items.length}</span>
        <label className="check"><input type="checkbox" checked={showChecked} onChange={(e) => setShowChecked(e.target.checked)} /> show checked</label>
      </p>
      {GROUPS.map(([kind, title, hint, quality]) => {
        const group = items.filter((it) => it.kind === kind);
        const list = group.filter((it) => showChecked || !done.has(it.key));
        if (!group.length) return null;
        const head = <>{title} <span className="count">{group.filter((it) => !done.has(it.key)).length} of {group.length}</span></>;
        const itemList = (shown) => (
          <ul className="q-list">
            {shown.map((it) => (
              <li key={it.key} className={done.has(it.key) ? "done" : ""}>
                <input type="checkbox" aria-label="Checked" checked={done.has(it.key)} onChange={(e) => onCheck(it.key, e.target.checked)} />
                <div>{body(it)}</div>
              </li>
            ))}
          </ul>
        );
        const partyFolds = kind === "gap" ? ["A", "B"].map((side) => [side, list.filter((it) => it.side === side)]) : [];
        const rows = (
          <>
            <p className="muted small">{hint}</p>
            {kind === "gap" ? partyFolds.map(([side, mine]) => {
              if (!mine.length) return null;
              if (mine.length <= GAP_FOLD) return <div key={side}>{itemList(mine)}</div>;
              const nDocs = new Set(model.data.units.filter((u) => u.described_party === P[side]).map((u) => u.doc)).size;
              return (
                <details key={side} className="q-fold">
                  <summary>
                    <Glyph side={side} /> {model.actorName(P[side])}: no statement in {mine.length} topic layers where the other party has one
                    <span className="muted"> · its statements come from {nDocs} document{nDocs === 1 ? "" : "s"}</span>
                  </summary>
                  {itemList(mine)}
                </details>
              );
            }) : itemList(list)}
          </>
        );
        return quality ? (
          <details key={kind} className="q-group">
            <summary><h3>{head} <span className="muted small">processing quality</span></h3></summary>
            {rows}
          </details>
        ) : (
          <section key={kind} className="q-group"><h3>{head}</h3>{rows}</section>
        );
      })}
      {items.length === 0 && <p className="muted">No open questions for this filter.</p>}
    </div>
  );
}

import { useEffect, useMemo, useState } from "react";
import {
  LAYERS, LABEL_TEXT, UNCLEAR, crossPartyStatus, isReview, isSemantic, layerName, layerType, relationSummary, unclearReason, unitNoteKey,
} from "./api.js";
import { Glyph } from "./shapes.jsx";

/** The right column: the topic summary, a hub's statements, or the selected statement with its passage and relations. */
export default function Inspector(props) {
  const { view } = props;
  let body;
  if (view.name === "topic" && view.selection) body = <Statement {...props} selection={view.selection} />;
  else if (view.name === "topic" && view.hub) body = <HubSummary {...props} />;
  else if (view.name === "topic") body = <TopicSummary {...props} />;
  else if (view.name === "document") body = <DocumentInfo {...props} docId={view.docId} />;
  else return null;
  return (
    <aside className={`inspector ${props.open === false ? "folded" : ""}`} aria-label="Source panel">
      <button type="button" className="insp-toggle" aria-expanded={props.open !== false} onClick={props.onToggle}
        title={props.open === false ? "Show details" : "Hide details"}>
        {props.open === false ? "‹" : "›"}
      </button>
      {props.open !== false && body}
    </aside>
  );
}

function StatementRow({ model, u, onClick, note }) {
  const side = model.groupOf(u);
  return (
    <li>
      <button type="button" className="row-btn" onClick={onClick}>
        <span className="row-text">{side && <Glyph side={side} />} {u.text}</span>
        <span className="row-meta muted">{note || u.types.map(layerType).join(", ")}</span>
      </button>
    </li>
  );
}

function HubSummary({ model, view, onSelect, onHub, onProfile }) {
  const hub = view.hub;
  const actor = hub.startsWith("p:") ? model.data.parties[hub.slice(2)] : hub.slice("actor:".length);
  const party = hub.startsWith("p:") ? hub.slice(2) : null;
  const units = model.topicById.get(view.topicId).units.map((id) => model.unitById.get(id))
    .filter((u) => u && (party ? model.groupOf(u) === party : u.described_party === actor));
  const tabs = [...LAYERS.map((l) => [l.key, l.name]), [UNCLEAR, "Unclear"]];
  const inTab = (key) => units.filter((u) => (key === UNCLEAR ? isReview(u) : !isReview(u) && u.types.includes(key)));
  const group = model.groupOf(units[0] || {}) || (hub.startsWith("p:") ? hub.slice(2) : null);
  return (
    <div className="insp-section">
      <div className="insp-top">
        <button type="button" className="ghost small" onClick={() => onHub(null)}>← All statements</button>
      </div>
      <h2>{group && <Glyph side={group} />} {model.actorName(actor)} <span className="count">{units.length}</span></h2>
      <p className="muted small">
        Everything this actor states in “{model.topicById.get(view.topicId)?.name}”.{" "}
        <button type="button" className="linkish" onClick={() => onProfile(actor)}>
          All topics ({new Set(model.data.units.filter((x) => x.described_party === actor && x.topic).map((x) => x.topic)).size})
        </button>
      </p>
      {tabs.map(([key, label]) => {
        const list = inTab(key);
        if (!list.length) return null;
        return (
          <section key={key} className="group">
            <h3>{label} <span className="count">{list.length}</span></h3>
            <ul className="rows">
              {list.map((u) => (
                <StatementRow key={u.id} model={model} u={u} onClick={() => onSelect({ unitId: u.id, layer: key })}
                  note={key === UNCLEAR ? unclearReason(u) : relationSummary(model, u, key) || ""} />
              ))}
            </ul>
          </section>
        );
      })}
      {units.length === 0 && <p className="muted small">No statements in this topic.</p>}
    </div>
  );
}

function TopicSummary({ model, view, onSelect, onQuestions, checks = [], notes, onNote, noteError }) {
  const layer = view.layer;
  if (layer === UNCLEAR) {
    const list = model.reviewUnits(view.topicId);
    return (
      <div className="insp-section">
        <p className="eyebrow">Unclear statements</p>
        <p className="small">
          The model could not tell what kind of statement these are, or whose view they state. They are not compared
          with anything. Read each passage and judge it yourself.
        </p>
        <ul className="rows">
          {list.map((u) => <StatementRow key={u.id} model={model} u={u} onClick={() => onSelect({ unitId: u.id, layer })} note={unclearReason(u)} />)}
        </ul>
      </div>
    );
  }
  const items = model.layerUnits(view.topicId, layer);
  const flagged = items.map((it) => it.unit).filter((u) => u.flags.length > 0);
  const review = model.reviewUnits(view.topicId);
  const pick = (u, l = layer) => () => onSelect({ unitId: u.id, layer: l });

  const Section = ({ title, hint, list, note, l }) =>
    list.length === 0 ? null : (
      <section className="group">
        <h3>{title} <span className="count">{list.length}</span></h3>
        {hint && <p className="muted small">{hint}</p>}
        <ul className="rows">
          {list.map((u) => <StatementRow key={u.id} model={model} u={u} onClick={pick(u, l)} note={note?.(u)} />)}
        </ul>
      </section>
    );

  const a = items.filter((it) => it.group === "A").length;
  const b = items.filter((it) => it.group === "B").length;
  const lname = layerName(layer).toLowerCase();
  return (
    <div className="insp-section">
      <p className="eyebrow">{model.topicById.get(view.topicId)?.name} · {layerName(layer)}</p>
      <p className="small">
        <button type="button" className="linkish" onClick={() => onQuestions({ topic: view.topicId })}>
          Open questions in this topic ({model.openQuestions().filter((q) => q.topic === view.topicId && !checks.includes(q.key)).length})
        </button>
      </p>
      {(a === 0 || b === 0) && (
        <p className="note">
          {a === 0 && b === 0
            ? `Neither party has any ${lname} in this topic.`
            : `${model.actorName(model.data.parties[a === 0 ? "A" : "B"])} has no ${lname} in this topic.`}{" "}
          Silence does not mean agreement.
        </p>
      )}
      <NoteBox noteKey={model.topicNoteKey(view.topicId)} notes={notes} onNote={onNote} error={noteError} label="Note on this topic" />
      <Section title="To check" list={flagged} note={(u) => u.flags.map((f) => f.kind.replace(/_/g, " ")).join(", ")} />
      <Section title="Type or view unclear" hint="Shown in the Unclear tab." list={review} l={UNCLEAR} note={unclearReason} />

    </div>
  );
}

/** The topics of a document in order of first appearance, numbered from 1, as the document view numbers them. */
export function docTopics(model, docId) {
  const seen = new Map();
  const units = model.data.units.filter((u) => u.doc === docId).sort((a, b) => a.start - b.start);
  for (const u of units) {
    if (!u.topic) continue;
    if (!seen.has(u.topic)) seen.set(u.topic, { id: u.topic, n: seen.size + 1, count: 0 });
    seen.get(u.topic).count += 1;
  }
  return [...seen.values()];
}
const TOPIC_COLORS = ["#4e79a7", "#f28e2b", "#e15759", "#76b7b2", "#59a14f", "#edc948", "#b07aa1", "#ff9da7", "#9c755f", "#7f7f7f"];
/** One of ten distinct topic colors (Tableau 10), repeating after ten so the topic number tells them apart. */
export const topicColor = (i) => TOPIC_COLORS[i % TOPIC_COLORS.length];

function DocumentInfo({ model, docId, docTopic, onDocTopic, onOpenTopic }) {
  const doc = model.docById.get(docId);
  const units = model.data.units.filter((u) => u.doc === docId);
  const skipped = (model.segmentsByDoc.get(docId) || []).filter((s) => s.extraction === "skipped").length;
  const topics = useMemo(() => docTopics(model, docId), [model, docId]);
  return (
    <div className="insp-section">
      <dl className="attrib">
        <dt>Author</dt><dd>{model.authorName(doc.source_owner)}</dd>
        {doc.provenance && <><dt>Source line</dt><dd>{doc.provenance}</dd></>}
        <dt>Statements</dt><dd>{units.length}</dd>
        <dt>Skipped</dt><dd>{skipped} sentences, greyed in the text</dd>
      </dl>
      {doc.pages_without_text.length > 0 && (
        <p className="error">Pages without a text layer: {doc.pages_without_text.join(", ")}. Their content is missing.</p>
      )}
      <h3>Topics in this document</h3>
      <ul className="doc-topics">
        {topics.map((t) => (
          <li key={t.id}>
            <button
              type="button"
              className={`doc-topic ${docTopic === t.id ? "on" : ""}`}
              style={{ "--c": topicColor(t.n - 1) }}
              onPointerEnter={() => onDocTopic?.(t.id)}
              onPointerLeave={() => onDocTopic?.(null)}
              onFocus={() => onDocTopic?.(t.id)}
              onBlur={() => onDocTopic?.(null)}
              onClick={() => onOpenTopic(t.id)}
            >
              <span className="tno">{t.n}</span> {model.topicById.get(t.id)?.name} <span className="count">{t.count}</span>
            </button>
          </li>
        ))}
      </ul>
      <p className="muted small">Each statement shows its topic number and a shape for whose view it states.</p>
    </div>
  );
}

function Statement({ model, view, selection, rejectedIds, rejectError, onReject, onUnreject, onCorrect, correctError, onSelect, onOpenDocument,
  onOpenTopic, notes, onNote, noteError }) {
  const u = model.unitById.get(selection.unitId);
  const layer = selection.layer;
  const doc = model.docById.get(u.doc);
  const [wide, setWide] = useState(false);
  const { before, after } = model.around(u, wide ? 600 : 160);
  const side = model.groupOf(u);

  return (
    <div className="insp-section">
      <div className="insp-top">
        <button type="button" className="ghost small" onClick={() => onSelect(null)}>← All statements</button>
      </div>
      <p className="eyebrow">
        {side && <Glyph side={side} />} {isReview(u) ? unclearReason(u) : `${model.actorName(u.described_party)} · ${u.types.map(layerType).join(", ")}`}
      </p>
      {!isReview(u) && u.types.length > 1 && (
        <p className="small cross-links">
          Also in{" "}
          {u.types.filter((t) => t !== layer).map((t) => (
            <button key={t} type="button" className="linkish" onClick={() => onSelect({ unitId: u.id, layer: t })}>{layerType(t)}</button>
          ))}
        </p>
      )}
      <p className="passage in-context">
        <span className="ctx">{before}</span>
        <mark>{u.text}</mark>
        <span className="ctx">{after}</span>
      </p>
      <button type="button" className="linkish small" onClick={() => setWide((w) => !w)}>{wide ? "less context" : "more context"}</button>
      <p className="muted small">
        {model.loc(u)}{" "}
        <button type="button" className="linkish" onClick={() => onOpenDocument(u.doc, { start: u.start, end: u.end })}>
          open document
        </button>
      </p>

      {u.flags.length > 0 && (
        <ul className="flags">
          {u.flags.map((f, i) => (
            <li key={i}><strong>{f.kind.replace(/_/g, " ")}</strong>: {f.note}</li>
          ))}
        </ul>
      )}

      {layer && layer !== UNCLEAR && (
        <>
          <CrossParty model={model} topicId={view.topicId} unitId={u.id} layer={layer} rejectedIds={rejectedIds}
            rejectError={rejectError} onReject={onReject} onUnreject={onUnreject} onSelect={onSelect} />
          <Checks model={model} unitId={u.id} layer={layer} group="context" title="Context checks" onSelect={onSelect} />
          <Checks model={model} unitId={u.id} layer={layer} group="same_party" title="Same-party checks" onSelect={onSelect} />
        </>
      )}

      <Passage model={model} u={u} topicId={view.topicId} onSelect={onSelect} onOpenTopic={onOpenTopic} />

      <section className="group">
        <h3>Who says this</h3>
        <Attribution model={model} u={u} />
        {doc.provenance && <p className="muted small">Source line: {doc.provenance}</p>}
        <Duplicates model={model} unit={u} onOpenDocument={onOpenDocument} />
      </section>
      <NoteBox noteKey={unitNoteKey(u)} notes={notes} onNote={onNote} error={noteError} label="Note" />
      <Correct key={`${u.id}:${u.types.join()}`} model={model} u={u} onCorrect={onCorrect} error={correctError} />
    </div>
  );
}

function Passage({ model, u, topicId, onSelect, onOpenTopic }) {
  const list = model.passageOf(u);
  if (list.length < 2) return null;
  const elsewhere = list.filter((x) => x.topic !== topicId).length;
  return (
    <section className="group">
      <h3>Same passage <span className="count">{list.length}</span></h3>
      {elsewhere > 0 && <p className="muted small">{elsewhere} of these statements are in other topics.</p>}
      <ol className="passage-list">
        {list.map((x) => {
          const here = x.id === u.id;
          const open = () => (x.topic === topicId
            ? onSelect({ unitId: x.id, layer: model.homeLayer(x) })
            : onOpenTopic(x.topic, { unitId: x.id, layer: model.homeLayer(x) }));
          return (
            <li key={x.id} className={here ? "here" : ""}>
              <button type="button" className="row-btn" disabled={here} onClick={open}>
                <span className="row-text"><Glyph side={model.groupOf(x) || "U"} /> {x.text}</span>
                <span className="row-meta muted">
                  {model.actorName(x.described_party)}
                  {x.topic !== topicId ? ` · in “${model.topicById.get(x.topic)?.name}”` : " · this topic"}
                </span>
              </button>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

function Attribution({ model, u }) {
  const speaker = model.actorName(u.speaker);
  const view = u.described_party;
  const author = model.authorName(u.source_owner);
  const lines = [];
  lines.push(
    u.speaker === "unclear"
      ? "The speaker is not clear from the text."
      : `Said by ${speaker}${u.speaker_method === "code" ? ", named in the document." : ". The model read this from the text."}`,
  );
  if (view === "unclear") lines.push("Whose view it states is not clear.");
  else if (view !== u.speaker) {
    lines.push(`${u.is_report ? "Reports" : "States"} the view of ${model.actorName(view)}. The model read this from the text.`);
  }
  if (u.source_owner === "other_actor") lines.push("The document does not state its author.");
  else if (u.source_owner !== u.speaker) lines.push(`The document is by ${author}.`);
  return (
    <ul className="attrib-lines small">
      {lines.map((l, i) => <li key={i}>{l}</li>)}
    </ul>
  );
}

function Correct({ model, u, onCorrect, error }) {
  const was = u.corrected || {};
  const actors = Object.keys(model.data.actors);
  const [types, setTypes] = useState(u.types);
  const toggle = (k) => setTypes((ts) => (ts.includes(k) ? ts.filter((t) => t !== k) : [...ts, k]));
  const Undo = ({ field, label }) => (
    <p className="muted small">
      Corrected by you. The pipeline said: {label}.{" "}
      <button type="button" className="linkish" onClick={() => onCorrect(u.id, field, null)}>Undo</button>
    </p>
  );
  return (
    <details className="group correct" open={Object.keys(was).length > 0}>
      <summary>Correct this statement</summary>
      <label className="field">
        Whose view
        <select value={u.described_party} onChange={(e) => onCorrect(u.id, "described_party", e.target.value)}>
          {!model.data.actors[u.described_party] && <option value={u.described_party}>{model.actorName(u.described_party)}</option>}
          {actors.map((a) => <option key={a} value={a}>{model.actorName(a)}</option>)}
        </select>
      </label>
      {"described_party" in was && <Undo field="described_party" label={model.actorName(was.described_party)} />}
      <fieldset className="field">
        <legend>Type</legend>
        {LAYERS.map((l) => (
          <label key={l.key} className="check">
            <input type="checkbox" checked={types.includes(l.key)} onChange={() => toggle(l.key)} /> {l.type}
          </label>
        ))}
        <button type="button" className="ghost small" disabled={!types.length || types.join() === u.types.join()}
          onClick={() => onCorrect(u.id, "types", types)}>Save type</button>
      </fieldset>
      {"types" in was && <Undo field="types" label={was.types.type_status === "ok" ? was.types.types.map(layerType).join(", ") : unclearReasonOf(was.types.type_status)} />}
      <label className="field">
        Topic
        <select value={model.topicById.get(u.topic)?.name} onChange={(e) => onCorrect(u.id, "topic_name", e.target.value)}>
          {model.data.topics.map((t) => <option key={t.id} value={t.name}>{t.name}</option>)}
        </select>
      </label>
      {"topic_name" in was && <Undo field="topic_name" label={was.topic_name} />}
      <p className="muted small">Relations are not recomputed. A statement moved to a party shows as not checked until the next run.</p>
      {error && <p className="error">Could not save: {error}</p>}
    </details>
  );
}
const unclearReasonOf = (status) => (status === "other" ? "not a fact, norm, or position" : "type unclear");

function NoteBox({ noteKey, notes = {}, onNote, error, label }) {
  const saved = notes[noteKey]?.text || "";
  const [text, setText] = useState(saved);
  useEffect(() => setText(saved), [noteKey, saved]);
  return (
    <section className="group note-box">
      <h3>{label}</h3>
      <textarea value={text} placeholder="Your note" rows={text ? 4 : 2}
        onChange={(e) => setText(e.target.value)}
        onBlur={() => text !== saved && onNote(noteKey, text)} />
      {notes[noteKey] && <p className="muted small">Saved {notes[noteKey].updated.replace("T", " ").slice(0, 16)}</p>}
      {error && <p className="error">Could not save the note: {error}</p>}
    </section>
  );
}

function Duplicates({ model, unit, onOpenDocument }) {
  const originalId = unit.duplicate_of || unit.id;
  const ids = [originalId, ...model.duplicatesOf(originalId)].filter((id) => id !== unit.id);
  if (ids.length === 0) return null;
  return (
    <>
      <h4>Same text, same source and attribution</h4>
      <ul className="plain-list">
        {ids.map((id) => {
          const d = model.unitById.get(id);
          return (
            <li key={id}>
              <button type="button" className="linkish" onClick={() => onOpenDocument(d.doc, { start: d.start, end: d.end })}>{model.loc(d)}</button>
            </li>
          );
        })}
      </ul>
    </>
  );
}

function Partner({ model, id, layer, onSelect, showTopic = false }) {
  const p = model.unitById.get(id);
  const side = model.groupOf(p);
  return (
    <button type="button" className="row-btn partner" onClick={() => onSelect({ unitId: id, layer })}>
      <span className="row-text">{side && <Glyph side={side} />} {p.text}</span>
      <span className="row-meta muted">
        {model.actorName(p.described_party)} · {model.loc(p)}{showTopic ? ` · in ${model.topicById.get(p.topic)?.name || "no topic"}` : ""}
      </span>
    </button>
  );
}

function RelationItem({ model, r, unitId, layer, rejectedIds, onReject, onUnreject, onSelect, showTopic }) {
  const rejected = rejectedIds.has(r.id);
  return (
    <li className={rejected ? "rejected" : ""}>
      <div className="rel-head">
        <span className={`chip tone-${rejected ? "rejected" : r.label}`}>
          {rejected ? `rejected (was ${LABEL_TEXT[r.label]})` : LABEL_TEXT[r.label]}
        </span>
        {rejected
          ? <button type="button" className="ghost small push-right" onClick={() => onUnreject(r.id)}>Undo</button>
          : <button type="button" className="ghost small push-right" onClick={() => onReject(r.id)}>Reject</button>}
      </div>
      <Partner model={model} id={model.partnerOf(r, unitId)} layer={layer} onSelect={onSelect} showTopic={showTopic} />
    </li>
  );
}

function CrossParty({ model, topicId, unitId, layer, rejectedIds, rejectError, onReject, onUnreject, onSelect }) {
  const u = model.unitById.get(unitId);
  if (u.side !== "A" && u.side !== "B") return null;
  const topic = model.topicById.get(topicId);
  const status = crossPartyStatus(model, unitId, layer);
  const fallbackNote = topic.fallback_used ? ` (top ${status.checked} by similarity, topic too large to check all)` : "";
  const other = model.actorName(model.data.parties[u.side === "A" ? "B" : "A"]);
  const shown = new Set([...topic.units, ...(topic.linked || [])]);
  const here = status.drawn.filter((r) => shown.has(model.partnerOf(r, unitId)));
  const elsewhere = status.drawn.filter((r) => !shown.has(model.partnerOf(r, unitId)));

  return (
    <section className="group">
      <h3>Relations with {other}</h3>
      {status.kind === "not_checked" && <p className="note">Not checked.</p>}
      {status.kind === "none_identified" && (
        <p className="note">No relation identified among {status.checked} checked statements{fallbackNote}.</p>
      )}
      {status.kind === "has" && <p className="muted small">{status.checked} statements checked{fallbackNote}.</p>}
      {[["In this topic", here, false], ["In other topics", elsewhere, true]].map(([title, list, showTopic]) => list.length > 0 && (
        <div key={title}>
          <h4>{title} <span className="count">{list.length}</span></h4>
          {showTopic && <p className="muted small">The clustering put these partners in other topics. Their topic shows this statement as linked.</p>}
          <ul className="rel-list">
            {list.map((r) => (
              <RelationItem key={r.id} model={model} r={r} unitId={unitId} layer={layer} rejectedIds={rejectedIds}
                onReject={onReject} onUnreject={onUnreject} onSelect={onSelect} showTopic={showTopic} />
            ))}
          </ul>
        </div>
      ))}
      {rejectError && <p className="error">Could not save the rejection: {rejectError}</p>}
      {status.undecided.length > 0 && (
        <>
          <h4>Undecided <span className="count">{status.undecided.length}</span></h4>
          <p className="muted small">The model withheld a label. These are not relationships.</p>
          <ul className="rel-list">
            {status.undecided.map((r) => (
              <li key={r.id}><Partner model={model} id={model.partnerOf(r, unitId)} layer={layer} onSelect={onSelect} /></li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function Checks({ model, unitId, layer, group, title, onSelect }) {
  const checked = model.assessedOf(unitId, layer, group);
  if (checked.length === 0) return null;
  const rels = model.relationsOf(unitId, layer, group);
  const shown = rels.filter((r) => isSemantic(r.label) || r.label === "unclear");
  const none = rels.filter((r) => r.label === "no_relation").length;
  return (
    <details className="group checks">
      <summary>
        {title} <span className="count">{shown.length} of {checked.length}</span>
      </summary>
      <p className="muted small">
        {none > 0 ? `No relation identified for ${none}. ` : ""}
        {group === "context" ? "These test factual consistency with background material, not agreement between the parties." : ""}
      </p>
      {shown.length > 0 && (
        <ul className="rel-list">
          {shown.map((r) => (
            <li key={r.id}>
              <span className={`chip tone-${r.label}`}>{LABEL_TEXT[r.label]}</span>
              <Partner model={model} id={model.partnerOf(r, unitId)} layer={layer} onSelect={onSelect} />
            </li>
          ))}
        </ul>
      )}
    </details>
  );
}

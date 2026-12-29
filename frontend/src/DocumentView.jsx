import { useEffect, useMemo, useRef } from "react";
import { SKIP_TEXT, cleanDocName, layerType } from "./api.js";
import { docTopics, topicColor } from "./SourcePanel.jsx";
import { Glyph } from "./shapes.jsx";

function pieces(text, units, skipped) {
  const marks = [];
  for (const u of units) marks.push({ start: u.start, end: u.end, kind: "unit", unit: u });
  for (const s of skipped) marks.push({ start: s.start, end: s.end, kind: "skipped", seg: s });
  marks.sort((a, b) => a.start - b.start);
  const out = [];
  let pos = 0;
  for (const m of marks) {
    if (m.start < pos) continue;
    if (m.start > pos) out.push({ kind: "other", start: pos, end: m.start });
    out.push(m);
    pos = m.end;
  }
  if (pos < text.length) out.push({ kind: "other", start: pos, end: text.length });
  return out;
}

/** One document with each statement marked by topic and party, and skipped text greyed. */
export default function DocumentView({ model, docId, focus, hoverTopic, onOpenUnit, onBack }) {
  const doc = model.docById.get(docId);
  const units = useMemo(() => model.data.units.filter((u) => u.doc === docId), [model, docId]);
  const skipped = (model.segmentsByDoc.get(docId) || []).filter((s) => s.extraction === "skipped");
  const focusRef = useRef(null);
  const topics = useMemo(() => docTopics(model, docId), [model, docId]);
  const topicNo = new Map(topics.map((t) => [t.id, t]));

  useEffect(() => {
    if (focusRef.current?.scrollIntoView) focusRef.current.scrollIntoView({ block: "center" });
  }, [docId, focus?.start, focus?.end]);

  const isFocus = (p) => focus && p.start === focus.start && p.end === focus.end;

  return (
    <div className="docview">
      <h2 className="doc-title">
        <button type="button" className="ghost back" aria-label="Back" onClick={onBack}>←</button> {cleanDocName(doc.name)}
      </h2>

      <div className={`doc-text ${hoverTopic ? "dim-others" : ""}`}>
        {pieces(doc.text, units, skipped).map((p, i) => {
          const text = doc.text.slice(p.start, p.end);
          const ref = isFocus(p) ? focusRef : null;
          if (p.kind === "unit") {
            const u = p.unit;
            const t = topicNo.get(u.topic);
            const group = model.groupOf(u);
            const topicName = model.topicById.get(u.topic)?.name;
            return (
              <span
                key={i}
                ref={ref}
                className={`d-unit${isFocus(p) ? " focus" : ""}${hoverTopic === u.topic ? " lit" : ""}`}
                style={t ? { "--c": topicColor(t.n - 1) } : undefined}
                role="button"
                tabIndex={0}
                title={`${topicName || "Background, in no topic"} · ${u.types.map(layerType).join(", ") || "in review"} · ${model.actorName(u.described_party)}.${topicName ? " Click to open it in its topic." : ""}`}
                onClick={() => onOpenUnit(u)}
                onKeyDown={(e) => (e.key === "Enter" ? onOpenUnit(u) : null)}
              >
                {t && <sup className="tno">{t.n}</sup>}
                {group && <Glyph side={group} size={11} />} {text}
              </span>
            );
          }
          if (p.kind === "skipped")
            return (
              <span
                key={i}
                ref={ref}
                className={`d-skipped${p.seg.possibly_missed ? " possibly" : ""}${isFocus(p) ? " focus" : ""}`}
                title={`Skipped: ${SKIP_TEXT[p.seg.skip_reason] || p.seg.skip_reason}${p.seg.possibly_missed ? ". Possibly missed." : ""}`}
              >
                {text}
              </span>
            );
          return <span key={i} className="d-other">{text}</span>;
        })}
      </div>

      {doc.removed_lines.length > 0 && (
        <details className="removed">
          <summary>Removed lines ({doc.removed_lines.length})</summary>
          <ul>
            {doc.removed_lines.map((r, i) => (
              <li key={i}>
                <span className="tag">{r.reason.replace(/_/g, " ")}</span> {r.page != null ? `p. ${r.page}: ` : ""}
                {r.text}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

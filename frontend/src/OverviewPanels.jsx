import { cleanDocName } from "./api.js";
import { Glyph } from "./shapes.jsx";

function Actors({ model, actor, onActor, onProfile, onClose }) {
  return (
    <ul className="actor-list">
      {model.actorList.map((a) => (
        <li key={a.id} className="actor-row">
          <button type="button" className={`actor-item ${actor === a.id ? "on" : ""}`} onClick={() => { onActor(a.id); onClose(); }}>
            <Glyph side={a.group} /> <span className="actor-name">{model.actorName(a.id)}</span> <span className="count">{a.n}</span>
          </button>
          <button type="button" className="ghost small" onClick={() => onProfile(a.id)}>Profile</button>
        </li>
      ))}
    </ul>
  );
}

function OldRejections({ staleRejections }) {
  return (
    <>
      <p className="muted small">Kept but not applied, because the passages or the label changed in this run.</p>
      <ul className="plain-list">
        {staleRejections.map((r, i) => (
          <li key={i} className="small">{r.layer}, {r.group.replace("_", " ")}, rejected “{r.label}”, {r.created}</li>
        ))}
      </ul>
    </>
  );
}

function Documents({ model, onOpenDocument }) {
  return (
    <ul className="doc-list">
      {model.data.documents.map((d) => (
        <li key={d.id}>
          <button type="button" className="doc-item" onClick={() => onOpenDocument(d.id, null)}>
            {cleanDocName(d.name)}
            <span className="muted small"> · {model.authorName(d.source_owner)}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}

/** The panels on the map (actors, places to check, documents), one open at a time. */
export default function OverviewPanels({ model, open, setOpen, actor, onActor, onProfile, staleRejections, onOpenDocument }) {
  const tabs = [
    ["actors", "Actors", model.actorList.length],
    ["docs", "Documents", model.data.documents.length],
    ...(staleRejections.length ? [["check", "Old rejections", staleRejections.length]] : []),
  ];
  return (
    <div className="ov-panels">
      <div className="ov-panel-tabs" role="tablist" aria-label="Panels">
        {tabs.map(([key, name, n]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={open === key}
            className={open === key ? "on" : ""}
            onClick={() => setOpen((o) => (o === key ? null : key))}
          >
            {name} <span className="count">{n}</span>
          </button>
        ))}
      </div>
      {open && (
        <div className="ov-panel" role="tabpanel">
          {open === "actors" && <Actors model={model} actor={actor} onActor={onActor} onProfile={onProfile} onClose={() => setOpen(null)} />}
          {open === "check" && (
            <OldRejections staleRejections={staleRejections} />
          )}
          {open === "docs" && <Documents model={model} onOpenDocument={onOpenDocument} />}
        </div>
      )}
    </div>
  );
}

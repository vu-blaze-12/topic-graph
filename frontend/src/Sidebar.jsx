import { useMemo, useState } from "react";
import { TIER_NAMES } from "./api.js";
import PartyFilter from "./PartyFilter.jsx";
import { Glyph } from "./shapes.jsx";

function MixBar({ m }) {
  const total = m.A + m.B + m.S + m.review || 1;
  return (
    <span className="mixbar" aria-hidden="true">
      <span className="mA" style={{ width: `${(100 * m.A) / total}%` }} />
      <span className="mB" style={{ width: `${(100 * m.B) / total}%` }} />
      <span className="mI" style={{ width: `${(100 * m.I) / total}%` }} />
      <span className="mM" style={{ width: `${(100 * m.M) / total}%` }} />
      <span className="mR" style={{ width: `${(100 * m.review) / total}%` }} />
    </span>
  );
}

function useSearch(model, query) {
  return useMemo(() => {
    const words = query.toLowerCase().split(/\s+/).filter((w) => w.length > 1);
    if (!words.length) return null;
    const hit = (text) => words.every((w) => text.toLowerCase().includes(w));
    return {
      topics: model.data.topics.filter((t) => hit(t.name)),
      actors: model.actorList.filter((a) => hit(model.actorName(a.id))),
      units: model.data.units.filter((u) => (u.topic || u.role === "background") && hit(u.text)),
    };
  }, [model, query]);
}

function mark(text, query) {
  const words = query.toLowerCase().split(/\s+/).filter((w) => w.length > 1);
  if (!words.length) return text;
  const re = new RegExp(`(${words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "gi");
  return text.split(re).map((part, i) => (i % 2 ? <mark key={i}>{part}</mark> : part));
}

function Results({ model, res, query, onOpenTopic, onOpenUnit, onProfile }) {
  const MAX = 30;
  return (
    <div className="search-results">
      {res.topics.length + res.actors.length + res.units.length === 0 && <p className="muted small">Nothing found.</p>}
      {res.topics.length > 0 && <h3 className="side-title">Topics <span className="count">{res.topics.length}</span></h3>}
      <ul className="plain-list">
        {res.topics.map((t) => (
          <li key={t.id}><button type="button" className="linkish" onClick={() => onOpenTopic(t.id)}>{mark(t.name, query)}</button></li>
        ))}
      </ul>
      {res.actors.length > 0 && <h3 className="side-title">Actors <span className="count">{res.actors.length}</span></h3>}
      <ul className="plain-list">
        {res.actors.map((a) => (
          <li key={a.id}>
            <button type="button" className="linkish" onClick={() => onProfile(a.id)}><Glyph side={a.group} /> {mark(model.actorName(a.id), query)}</button>
          </li>
        ))}
      </ul>
      {res.units.length > 0 && <h3 className="side-title">Statements <span className="count">{res.units.length}</span></h3>}
      <ul className="plain-list search-units">
        {res.units.slice(0, MAX).map((u) => (
          <li key={u.id}>
            <button type="button" className="linkish" onClick={() => onOpenUnit(u)}>
              {model.groupOf(u) && <Glyph side={model.groupOf(u)} />} {mark(u.text, query)}
            </button>
            <span className="muted small"> · {model.topicById.get(u.topic)?.name || "background"}</span>
          </li>
        ))}
      </ul>
      {res.units.length > MAX && <p className="muted small">{res.units.length - MAX} more. Add a word to narrow the search.</p>}
    </div>
  );
}

const FEW_POSITIONS = 5;

function Perspective({ data, us, onUs }) {
  const name = (side) => data.actors[data.parties[side]]?.name || side;
  const positions = data.units.filter((u) => u.role === "party" && u.side === us && u.types.includes("position")).length;
  return (
    <fieldset className="perspective">
      <legend className="side-title">Rank topics for</legend>
      {["A", "B"].map((side) => (
        <label key={side} className={`perspective-option side${side} ${us === side ? "on" : ""}`}>
          <input type="radio" name="perspective" value={side} checked={us === side} onChange={() => onUs(side)} />
          {name(side)}
        </label>
      ))}
      {positions < FEW_POSITIONS && (
        <p className="note small">
          {name(us)} states only {positions} position{positions === 1 ? "" : "s"}. The ranking for this side rests on {positions === 1 ? "it" : "them"} and changes easily.
        </p>
      )}
    </fieldset>
  );
}

/** The left navigation with the case title, the perspective, the party filter, a search, the topics in ranked order and the statements that fit no topic. */
export default function Sidebar({ model, caseData, parties, onParties, view, open, onOverview, onOpenTopic, onOpenUnit, onProfile, onHoverTopic, us = "A", onUs }) {
  const { data, noTopic } = model;
  const ranked = model.topics.some((t) => t.rank?.[us]);
  const topics = ranked
    ? [...model.topics].sort((a, b) => (a.rank?.[us]?.position ?? 1e9) - (b.rank?.[us]?.position ?? 1e9))
    : [...model.topics].sort((a, b) => b.units.length - a.units.length);
  const [query, setQuery] = useState("");
  const res = useSearch(model, query);

  return (
    <nav className={`sidebar ${open ? "open" : ""}`} aria-label="Case navigation">
      <div className="side-head">
        <a href="/" className="muted small all-cases">← All cases</a>
        <h1><button type="button" className="linkish title-link" onClick={onOverview}>{data.case.title}</button></h1>
      </div>

      {ranked && onUs && <Perspective data={data} us={us} onUs={onUs} />}

      <PartyFilter data={caseData} parties={parties} onParties={onParties} />

      <input type="search" className="side-search" placeholder="Search" aria-label="Search topics, actors, and statements"
        value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => e.key === "Escape" && setQuery("")} />
      {res && <Results model={model} res={res} query={query} onOpenTopic={onOpenTopic} onOpenUnit={onOpenUnit} onProfile={onProfile} />}

      {!res && <h3 className="side-title">Topics <span className="count">{topics.length}</span></h3>}
      {!res && <ul className="topic-list">
        {topics.map((t) => {
          const m = model.mix(t.id);
          const on = view.name === "topic" && view.topicId === t.id;
          const r = t.rank?.[us];
          return (
            <li key={t.id}>
              <button
                type="button"
                className={`topic-item ${on ? "on" : ""}`}
                onClick={() => onOpenTopic(t.id)}
                onPointerEnter={() => onHoverTopic(t.id)}
                onPointerLeave={() => onHoverTopic(null)}
                onFocus={() => onHoverTopic(t.id)}
                onBlur={() => onHoverTopic(null)}
              >
                <span className="topic-row">
                  {r && <span className={`tier tier-${r.tier}`}>{r.position}</span>}
                  <span className="topic-name">{t.name}</span>
                  <span className="count">{t.units.length}</span>
                </span>
                <MixBar m={m} />
                <span className="topic-meta muted">
                  {r ? TIER_NAMES[r.tier] : `A ${m.A} · B ${m.B} · involved ${m.I} · media ${m.M}`}
                  {model.attributionFlags(t.id) > 0 ? ` · ⚑ ${model.attributionFlags(t.id)}` : ""}
                </span>
              </button>
            </li>
          );
        })}
      </ul>}
      {!res && noTopic && (
        <>
          <h3 className="side-title">Without a topic</h3>
          <button
            type="button"
            className={`topic-item no-topic ${view.name === "topic" && view.topicId === noTopic.id ? "on" : ""}`}
            onClick={() => onOpenTopic(noTopic.id)}
          >
            <span className="topic-row">
              <span className="topic-name">{noTopic.name}</span>
              <span className="count">{noTopic.units.length}</span>
            </span>
            <span className="topic-meta muted">Statements that fit no topic. They are not compared.</span>
          </button>
        </>
      )}
    </nav>
  );
}

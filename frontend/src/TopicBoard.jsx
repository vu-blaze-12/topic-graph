import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { ALL, LABEL_TEXT, LAYERS, TIER_NAMES, TONE, UNCLEAR, crossPartyStatus, displayText, typeWords, unclearReason } from "./api.js";
import { Glyph } from "./shapes.jsx";
import TopicGraph from "./TopicGraph.jsx";

const DASH = { agree: "", conflict: "7 4", differ: "2 4", rejected: "3 3" };

function orderCards(model, items, layer) {
  const a = items.filter((it) => it.group === "A").map((it) => it.unit);
  const b = items.filter((it) => it.group === "B").map((it) => it.unit);
  const rels = (id) => crossPartyStatus(model, id, layer).drawn;
  a.sort((x, y) => rels(y.id).length - rels(x.id).length || x.start - y.start);
  const row = new Map(a.map((u, i) => [u.id, i]));
  const pull = (u) => {
    const rs = rels(u.id).map((r) => row.get(model.partnerOf(r, u.id))).filter((v) => v !== undefined);
    return rs.length ? rs.reduce((s, v) => s + v, 0) / rs.length : Infinity;
  };
  b.sort((x, y) => pull(x) - pull(y) || x.start - y.start);
  const byActor = (group) => {
    const m = new Map();
    for (const it of items.filter((x) => x.group === group)) {
      const k = it.unit.described_party;
      if (!m.has(k)) m.set(k, []);
      m.get(k).push(it.unit);
    }
    return [...m.entries()].sort((x, y) => y[1].length - x[1].length);
  };
  return { a, b, involved: [...byActor("U"), ...byActor("I")], media: byActor("M") };
}

function Card({ model, u, layer, state, onSelect, cardRef }) {
  const status = crossPartyStatus(model, u.id, layer);
  const isParty = u.side === "A" || u.side === "B";
  return (
    <button
      type="button"
      ref={cardRef}
      className={`card ${state}`}
      aria-pressed={state === "selected"}
      onClick={() => onSelect(state === "selected" ? null : { unitId: u.id, layer })}
    >
      <span className="card-text">{displayText(u)}</span>
      <span className="card-meta">
        {layer === ALL && <span className="mini">{typeWords(u)}</span>}
        {layer === UNCLEAR && <span className="mini">{unclearReason(u)}</span>}
        {u.flags.length > 0 && <span className="mini flag" title={u.flags.map((f) => f.note).join("\n")}>⚑ {u.flags.length}</span>}
        {isParty && status.drawn.length > 0 && <span className="mini rel">{status.drawn.length} relation{status.drawn.length > 1 ? "s" : ""}</span>}
        {isParty && status.undecided.length > 0 && <span className="mini undecided">{status.undecided.length} undecided</span>}
        {isParty && status.kind === "none_identified" && <span className="mini none">no relation identified</span>}
        {isParty && status.kind === "not_checked" && <span className="mini none">not checked</span>}
      </span>
    </button>
  );
}

function CountStrip({ model, items, layer }) {
  if (layer === UNCLEAR) return <p className="count-strip"><span>{items.length} unclear, never compared</span></p>;
  const a = items.filter((it) => it.group === "A");
  const b = items.filter((it) => it.group === "B");
  const ctx = items.length - a.length - b.length;
  let rel = 0, und = 0;
  for (const it of a) {
    const s = crossPartyStatus(model, it.unit.id, layer);
    rel += s.drawn.length;
    und += s.undecided.length;
  }
  const name = (side) => model.actorName(model.data.parties[side]);
  return (
    <p className="count-strip">
      <span><Glyph side="A" /> {name("A")} {a.length}</span>
      <span><Glyph side="B" /> {name("B")} {b.length}</span>
      <span>others {ctx}</span>
      {a.length > 0 && b.length > 0 && <span>{rel} relation{rel === 1 ? "" : "s"}{und > 0 ? `, ${und} undecided` : ""}</span>}
    </p>
  );
}

/** One topic in one layer, as the topic graph or as a board with party A and B columns. */
export default function TopicBoard({ model, topicId, layer, onLayer, mode = "graph", onMode, selection, rejectedIds, onSelect, onOverview, enter, hub, onHub, notes, us = "A", onOpenUnit }) {
  const topic = model.topicById.get(topicId);
  const counts = useMemo(
    () => Object.fromEntries([ALL, ...LAYERS.map((l) => l.key), UNCLEAR].map((k) => [k, model.layerUnits(topicId, k).length])),
    [model, topicId],
  );
  const items = useMemo(() => model.layerUnits(topicId, layer), [model, topicId, layer]);
  const { a, b, involved, media } = useMemo(() => orderCards(model, items, layer), [model, items, layer]);

  const selectedId = selection?.layer === layer ? selection.unitId : null;
  const status = selectedId ? crossPartyStatus(model, selectedId, layer) : null;
  const partners = new Set((status?.drawn || []).map((r) => model.partnerOf(r, selectedId)));
  const undecided = new Set((status?.undecided || []).map((r) => model.partnerOf(r, selectedId)));
  const stateOf = (id) =>
    !selectedId ? "" : id === selectedId ? "selected" : partners.has(id) ? "partner" : undecided.has(id) ? "undecided-partner" : "dim";

  const boardRef = useRef(null);
  const cardEls = useRef(new Map());
  const [curves, setCurves] = useState([]);
  useLayoutEffect(() => {
    const measure = () => {
      const board = boardRef.current;
      if (!board || !status) return setCurves([]);
      const box = board.getBoundingClientRect();
      const rect = (id) => {
        const el = cardEls.current.get(id);
        if (!el) return null;
        const r = el.getBoundingClientRect();
        return { left: r.left - box.left, right: r.right - box.left, mid: r.top - box.top + r.height / 2 };
      };
      const from = rect(selectedId);
      const sel = model.unitById.get(selectedId);
      const out = [];
      for (const r of status.drawn) {
        const pid = model.partnerOf(r, selectedId);
        const to = rect(pid);
        if (!from || !to) continue;
        const [left, right] = sel.side === "A" ? [from, to] : [to, from];
        out.push({
          r, x1: left.right, y1: left.mid, x2: right.left, y2: right.mid,
          rejected: rejectedIds.has(r.id),
        });
      }
      setCurves(out);
    };
    measure();
    const raf = requestAnimationFrame(measure);
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    if (ro && boardRef.current) ro.observe(boardRef.current);
    return () => {
      cancelAnimationFrame(raf);
      ro?.disconnect();
    };
  }, [selectedId, layer, topicId, rejectedIds, a, b, mode]);

  const setRef = (id) => (el) => (el ? cardEls.current.set(id, el) : cardEls.current.delete(id));
  const partyName = (side) => model.actorName(model.data.parties[side]);

  return (
    <div className="canvas-wrap">
      <div className="toolbar">
        <div>
          <h2 className="board-title">
            {topic.rank?.[us] && <span className={`tier tier-${topic.rank[us].tier}`} title={TIER_NAMES[topic.rank[us].tier]}>{topic.rank[us].position}</span>}
            {topic.name}
          </h2>
          {topic.rank?.[us] && <p className="small rank-why">{TIER_NAMES[topic.rank[us].tier]}: {topic.rank[us].reason}</p>}
          <CountStrip model={model} items={items} layer={layer} />
          {topic.fallback_used && <p className="muted small">Too large to check all pairs. The top candidates by similarity were checked.</p>}
          {topic.no_topic && <p className="muted small">These statements fit no topic. They were not compared with each other, so they have no relations.</p>}
        </div>
        <div className="toolbar-right">
        <div className="segmented" role="tablist" aria-label="View">
          {[["graph", "Graph"], ["board", "Board"]].map(([key, name]) => (
            <button key={key} type="button" role="tab" aria-selected={mode === key} className={mode === key ? "on" : ""} onClick={() => onMode(key)}>
              {name}
            </button>
          ))}
        </div>
        <div className="segmented" role="tablist" aria-label="Layer">
          {[{ key: ALL, name: "All" }, ...LAYERS].map((l) => (
            <button
              key={l.key}
              type="button"
              role="tab"
              aria-selected={layer === l.key}
              disabled={counts[l.key] === 0}
              className={layer === l.key ? "on" : ""}
              onClick={() => onLayer(l.key)}
            >
              {l.name} <span className="count">{counts[l.key]}</span>
            </button>
          ))}
          {counts[UNCLEAR] > 0 && (
            <button
              type="button"
              role="tab"
              aria-selected={layer === UNCLEAR}
              className={`tab-unclear ${layer === UNCLEAR ? "on" : ""}`}
              title="Type or whose view unclear. Never compared."
              onClick={() => onLayer(UNCLEAR)}
            >
              Unclear <span className="count">{counts[UNCLEAR]}</span>
            </button>
          )}
        </div>
        </div>
      </div>

      {mode !== "board" ? (
        <div className="canvas">
          <TopicGraph model={model} topicId={topicId} layer={layer} selection={selection} rejectedIds={rejectedIds} onSelect={onSelect}
            onZoomOut={onOverview} enter={enter} hub={hub} onHub={onHub} notes={notes} onOpenUnit={onOpenUnit} />
        </div>
      ) : (
      <>
      <div
        className="board-scroll"
        onClick={(ev) => {
          if (!ev.target.closest(".card")) onSelect(null);
        }}
      >
        <div className="board" ref={boardRef}>
          <section className="lane laneA" aria-label={partyName("A")}>
            <h3><Glyph side="A" /> {partyName("A")} <span className="count">{a.length}</span></h3>
            {a.length === 0 && <p className="muted small">No statements in this layer. Silence does not mean agreement.</p>}
            {a.map((u) => <Card key={u.id} model={model} u={u} layer={layer} state={stateOf(u.id)} onSelect={onSelect} cardRef={setRef(u.id)} />)}
          </section>

          <div className="gutter" aria-hidden="true" />

          <section className="lane laneB" aria-label={partyName("B")}>
            <h3><Glyph side="B" /> {partyName("B")} <span className="count">{b.length}</span></h3>
            {b.length === 0 && <p className="muted small">No statements in this layer. Silence does not mean agreement.</p>}
            {b.map((u) => <Card key={u.id} model={model} u={u} layer={layer} state={stateOf(u.id)} onSelect={onSelect} cardRef={setRef(u.id)} />)}
          </section>

          {[["I", "Involved actors", involved], ["M", "Media and reports", media]].map(([g, title, groups]) =>
            groups.length === 0 ? null : (
              <section key={g} className="lane laneS" aria-label={title}>
                <h3><Glyph side={g} /> {title} <span className="count">{groups.reduce((n, [, us]) => n + us.length, 0)}</span></h3>
                <div className="actor-groups">
                  {groups.map(([actor, us]) => (
                    <div key={actor} className="actor-group">
                      <h4>{model.actorName(actor)} <span className="count">{us.length}</span></h4>
                      {us.map((u) => <Card key={u.id} model={model} u={u} layer={layer} state={stateOf(u.id)} onSelect={onSelect} cardRef={setRef(u.id)} />)}
                    </div>
                  ))}
                </div>
              </section>
            ))}

          <svg className="curves" aria-hidden="true">
            {curves.map(({ r, x1, y1, x2, y2, rejected }) => {
              const tone = rejected ? "rejected" : TONE[r.label];
              const mx = (x1 + x2) / 2;
              const text = rejected ? "rejected" : LABEL_TEXT[r.label];
              const w = text.length * 6.4 + 14;
              return (
                <g key={r.id} className={`tg-rel tone-${tone}`}>
                  <path d={`M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`} fill="none" strokeDasharray={DASH[tone]} />
                  <rect x={mx - w / 2} y={(y1 + y2) / 2 - 10} width={w} height={20} rx={10} />
                  <text x={mx} y={(y1 + y2) / 2} dy="0.35em" textAnchor="middle">{text}</text>
                </g>
              );
            })}
          </svg>
        </div>
      </div>

      <div className="legend canvas-legend">
        <span><svg width="26" height="10" aria-hidden="true"><line className="lg tone-agree" x1="1" y1="5" x2="25" y2="5" /></svg> agree</span>
        <span><svg width="26" height="10" aria-hidden="true"><line className="lg tone-conflict" x1="1" y1="5" x2="25" y2="5" strokeDasharray={DASH.conflict} /></svg> conflict</span>
        <span><svg width="26" height="10" aria-hidden="true"><line className="lg tone-differ" x1="1" y1="5" x2="25" y2="5" strokeDasharray={DASH.differ} /></svg> different preferences</span>
      </div>
      </>
      )}
    </div>
  );
}

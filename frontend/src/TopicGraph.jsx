import { useCallback, useMemo, useState } from "react";
import { forceCollide, forceManyBody, forceX, forceY } from "d3-force";
import { ALL, LABEL_TEXT, TONE, UNCLEAR, crossPartyStatus, displayText, layerName, typeWords, unclearReason, unitNoteKey } from "./api.js";
import ForceGraph from "./ForceGraph.jsx";
import { rectCollide, separateRects } from "./forces.js";
import { Glyph } from "./shapes.jsx";

const DASH = { agree: "", conflict: "10 6", differ: "1 7", rejected: "3 5" };
const hubName = (model, actor) => (actor === "unclear" ? "Whose view unclear" : model.actorName(actor));

const CARD_W = 260;
const LEAD_IN_HEIGHT = 40;
const LINKED_HEIGHT = 23;
const CHARS_PER_LINE = 31;
const META_WIDTH = CARD_W - 28;
const META_ROW = 20;
const chipWidth = (label) => label.length * 6.3 + 18;

function metaRows(chips) {
  let rows = 1, used = 0;
  for (const w of chips) {
    if (used > 0 && used + 4 + w > META_WIDTH) {
      rows += 1;
      used = 0;
    }
    used += (used > 0 ? 4 : 0) + w;
  }
  return rows;
}

function cardHeight(model, u, layer, isParty) {
  const lines = Math.ceil(displayText(u).length / CHARS_PER_LINE);
  const status = isParty ? crossPartyStatus(model, u.id, layer) : null;
  const chips = [
    ...(layer === ALL ? [chipWidth(typeWords(u))] : []),
    ...(u.flags.length ? [chipWidth("⚑ 1")] : []),
    ...(status?.drawn.length ? [chipWidth("10 rel.")] : []),
    ...(status?.undecided.length ? [chipWidth("10 undecided")] : []),
    ...(status?.kind === "none_identified" ? [chipWidth("no relation")] : []),
  ];
  const who = isParty ? 0 : 23;
  return 16 + who + lines * 18 + 5 + metaRows(chips) * META_ROW + 4;
}
const textWidth = (t) => t.length * 7.2 + 34;
const FAR_CHAR_WIDTH = 10.5;
const farLabelWidth = (h) => Math.max(h.label.length, h.folded ? `${h.folded} folded · click to show`.length : 0) * FAR_CHAR_WIDTH + 20;
const EMPTY = new Set();
const ALL_HUBS = "all hubs";
const hubOf = (it) => (it.group === "A" || it.group === "B" ? `p:${it.group}` : `actor:${it.unit.described_party}`);

const RING_GAP = 22;
const radial = (c, a, half) => Math.abs((c.w / 2) * Math.cos(a)) + Math.abs((c.h / 2) * Math.sin(a))
  + Math.abs(Math.cos(a)) * (half + 14) + Math.abs(Math.sin(a)) * 56;
const along = (c, a) => Math.abs(c.w * Math.sin(a)) + Math.abs(c.h * Math.cos(a)) + RING_GAP;
const anyCardsTouch = (cards) => cards.some((a, i) => cards.some((b, j) => j > i
  && Math.abs(a.ox - b.ox) < (a.w + b.w) / 2 + 8 && Math.abs(a.oy - b.oy) < (a.h + b.h) / 2 + 8));

function growRingUntilClear(cards, facing, labelHalf = 60) {
  for (let grow = 1; ; grow *= 1.06) {
    const r = placeRing(cards, facing, grow, labelHalf);
    if (grow > 2 || !anyCardsTouch(cards)) return r;
  }
}

function placeRing(cards, facing, grow, half) {
  const n = cards.length;
  if (!n) return 60;
  const left = [], right = [];
  cards.forEach((c, i) => {
    if (i > 0) (i % 2 ? right : left).push(c);
  });
  const circ = [...left.reverse(), cards[0], ...right];
  const mid = left.length;
  let ang = circ.map((_, i) => facing + ((i - mid) * 2 * Math.PI) / n);
  let R = 0;
  for (let iter = 0; iter < 3; iter++) {
    const ext = circ.map((c, i) => along(c, ang[i]) * grow);
    const total = ext.reduce((a, b) => a + b, 0);
    R = Math.max(total / (2 * Math.PI), ...circ.map((c, i) => radial(c, ang[i], half) * grow));
    const k = (2 * Math.PI * R) / total;
    const pos = [];
    let acc = 0;
    ext.forEach((e, i) => {
      pos.push(acc + (e * k) / 2);
      acc += e * k;
    });
    ang = pos.map((p) => facing + (p - pos[mid]) / R);
  }
  if (n === 1) {
    ang = [facing];
    R = radial(cards[0], facing, half);
  }
  circ.forEach((c, i) => {
    c.ox = R * Math.cos(ang[i]);
    c.oy = R * Math.sin(ang[i]);
    c.ringR = R;
  });
  return Math.max(60, ...cards.map((c) => Math.hypot(Math.abs(c.ox) + c.w / 2, Math.abs(c.oy) + c.h / 2)));
}

const foldable = (model, it) => it.group === "I" || it.group === "M";
const isFolded = (model, it, hub, opened, keep) => foldable(model, it) && !opened.has(hub) && !keep.has(it.unit.id);

const COLUMN_GAP = 16;
const COLUMN_GAP_X = 24;
const MAX_COLUMN_HEIGHT = 760;
const ACTOR_ROW_GAP = 60;
function columns(cards, related, side, labelHalf, targets = null) {
  const dir = side === "A" ? 1 : -1;
  const x0 = CARD_W / 2 + Math.max(46, labelHalf + 14);
  const setAt = (c, x, y) => {
    c.ox = x;
    c.oy = y;
    c.col = { x, y };
    c.ringR = Math.hypot(x, y);
  };
  const wrapped = (list, sign) => {
    const cols = [[]];
    let height = 0;
    for (const c of list) {
      if (cols[cols.length - 1].length && height + c.h > MAX_COLUMN_HEIGHT) {
        cols.push([]);
        height = 0;
      }
      cols[cols.length - 1].push(c);
      height += c.h + COLUMN_GAP;
    }
    cols.forEach((col, k) => {
      const total = col.reduce((a, c) => a + c.h, 0) + COLUMN_GAP * Math.max(0, col.length - 1);
      let y = -total / 2;
      for (const c of col) {
        setAt(c, sign * (x0 + k * (CARD_W + COLUMN_GAP_X)), y + c.h / 2);
        y += c.h + COLUMN_GAP;
      }
    });
  };
  const facing = (list, sign) => {
    if (!targets) {
      const total = list.reduce((a, c) => a + c.h, 0) + COLUMN_GAP * Math.max(0, list.length - 1);
      let y = -total / 2;
      for (const c of list) {
        setAt(c, sign * x0, y + c.h / 2);
        y += c.h + COLUMN_GAP;
      }
      return;
    }
    const order = [...list].sort((a, b) => targets.get(a.id) - targets.get(b.id));
    let bottom = -Infinity;
    const ys = order.map((c) => {
      const y = Math.max(targets.get(c.id), bottom + COLUMN_GAP + c.h / 2);
      bottom = y + c.h / 2;
      return y;
    });
    const shift = order.reduce((a, c, k) => a + targets.get(c.id) - ys[k], 0) / Math.max(1, order.length);
    order.forEach((c, k) => setAt(c, sign * x0, ys[k] + shift));
  };
  facing(related, dir);
  wrapped(cards.filter((c) => !related.includes(c)), -dir);
  const reach = (sign) => Math.max(0, ...cards.filter((c) => Math.sign(c.ox) === sign).map((c) => Math.abs(c.ox) + c.w / 2));
  return {
    r: Math.max(60, ...cards.map((c) => Math.hypot(Math.abs(c.ox) + c.w / 2, Math.abs(c.oy) + c.h / 2))),
    inner: reach(dir),
    halfH: Math.max(0, ...cards.map((c) => Math.abs(c.oy) + c.h / 2)),
  };
}

function orderByPartners(listA, listB, partners) {
  let a = [...listA], b = [...listB];
  const mean = (c, pos) => {
    const ps = partners(c).filter((p) => pos.has(p));
    return ps.length ? ps.reduce((s, p) => s + pos.get(p), 0) / ps.length : Infinity;
  };
  for (let round = 0; round < 6; round++) {
    const posA = new Map(a.map((c, k) => [c.id, k]));
    b = [...b].sort((x, y) => mean(x, posA) - mean(y, posA));
    const posB = new Map(b.map((c, k) => [c.id, k]));
    a = [...a].sort((x, y) => mean(x, posB) - mean(y, posB));
  }
  return [a, b];
}

function buildGraph(model, topicId, layer, opened = new Set(), keep = new Set()) {
  const items = model.layerUnits(topicId, layer, true);
  const groups = new Map();
  const links = [];
  for (const it of items) {
    const u = it.unit;
    const hub = hubOf(it);
    if (!groups.has(hub)) groups.set(hub, { side: it.group, actor: u.described_party, party: hub.startsWith("p:"), cards: [], folded: 0, flagged: 0 });
    if (isFolded(model, it, hub, opened, keep)) {
      groups.get(hub).folded += 1;
      if (u.flags.length) groups.get(hub).flagged += 1;
      continue;
    }
    const lead = model.leadIn(u);
    const isParty = it.group === "A" || it.group === "B";
    groups.get(hub).cards.push({ id: it.key, kind: "card", side: it.group, unit: u, lead, linked: !!it.linked, w: CARD_W,
      h: cardHeight(model, u, layer, isParty) + (lead ? LEAD_IN_HEIGHT : 0) + (it.linked ? LINKED_HEIGHT : 0),
      home: hub });
    links.push({ source: it.key, target: hub, group: it.group });
  }
  const nParty = items.filter((it) => it.group === "A" || it.group === "B").length;
  if (nParty || layer !== UNCLEAR) {
    for (const side of ["A", "B"]) {
      if (!groups.has(`p:${side}`)) groups.set(`p:${side}`, { side, actor: model.data.parties[side], party: true, cards: [], folded: 0, flagged: 0 });
    }
  }
  const rel = (c) => crossPartyStatus(model, c.unit.id, layer).drawn.length;
  const nodes = [];
  const sunR = new Map();
  const extent = new Map();
  const partners = (c) => crossPartyStatus(model, c.unit.id, layer).drawn.map((r) => `${model.partnerOf(r, c.unit.id)}@${layer}`);
  const relatedOf = (side) => {
    const g = groups.get(`p:${side}`);
    if (!g) return [];
    g.cards.sort((a, b) => a.unit.start - b.unit.start);
    return g.cards.filter((c) => rel(c) > 0);
  };
  const [orderA, orderB] = orderByPartners(relatedOf("A"), relatedOf("B"), partners);
  const partyLabelHalf = (g) => (`${model.actorName(model.data.parties[g.side])} ${g.cards.filter((c) => !c.linked).length + g.folded}`.length * FAR_CHAR_WIDTH + 20) / 2;
  for (const [side, related] of [["A", orderA], ["B", orderB]]) {
    const id = `p:${side}`;
    const g = groups.get(id);
    if (!g || !related.length) continue;
    let targets = null;
    if (side === "B" && orderA.length) {
      const yOf = new Map(orderA.map((c) => [c.id, c.oy]));
      targets = new Map(related.map((c) => {
        const ys = partners(c).filter((p) => yOf.has(p)).map((p) => yOf.get(p));
        return [c.id, ys.length ? ys.reduce((s, y) => s + y, 0) / ys.length : 0];
      }));
    }
    const e = columns(g.cards, related, side, partyLabelHalf(g), targets);
    sunR.set(id, e.r);
    extent.set(id, e);
  }
  for (const [id, g] of groups) {
    if (extent.has(id)) {
      nodes.push(...g.cards);
      continue;
    }
    const facing = g.side === "A" ? 0 : g.side === "B" ? Math.PI : g.side === "M" ? Math.PI / 2 : -Math.PI / 2;
    const name = g.party ? model.actorName(model.data.parties[g.side]) : hubName(model, g.actor);
    sunR.set(id, growRingUntilClear(g.cards, facing, textWidth(`${name} ${g.cards.length + g.folded}`) / 2));
    nodes.push(...g.cards);
  }
  const rA = sunR.get("p:A") || 0, rB = sunR.get("p:B") || 0;
  const GAP = 320;
  const hubNode = (id, g) => {
    const n = g.cards.filter((c) => !c.linked).length + g.folded;
    const name = g.party ? model.actorName(model.data.parties[g.side]) : hubName(model, g.actor);
    const r = (g.party ? 20 : 12) + 3 * Math.sqrt(n);
    return { id, kind: g.party ? "party" : "actor", side: g.side, actor: g.actor, n, folded: g.folded, flagged: g.flagged, r, label: `${name} ${n}`,
      sunR: sunR.get(id), w: Math.max(textWidth(`${name} ${n}`), 2 * r), h: 2 * r + (g.folded ? 62 : 38) };
  };
  const halfH = (id) => extent.get(id)?.halfH ?? sunR.get(id) ?? 0;
  const spread = Math.max(halfH("p:A"), halfH("p:B")) / 0.6;
  const innerA = extent.get("p:A")?.inner ?? rA, innerB = extent.get("p:B")?.inner ?? rB;
  const hubs = new Map();
  for (const [id, g] of groups) {
    const h = hubNode(id, g);
    if (g.party) {
      h.fx = g.side === "A" ? -(innerA + GAP / 2) : innerB + GAP / 2;
      h.fy = 0;
      [h.x, h.y] = [h.fx, h.fy];
    }
    hubs.set(id, h);
    nodes.push(h);
  }
  const rowWidth = Math.max(900, 2 * (Math.max(innerA, innerB) + GAP / 2));
  for (const dir of [-1, 1]) {
    const actors = [...hubs.values()].filter((h) => h.kind === "actor" && (h.side === "M" ? -1 : 1) === dir).sort((a, b) => b.sunR - a.sunR);
    const half = (h) => Math.max(h.sunR, farLabelWidth(h) / 2 + 12);
    const rows = [[]];
    let used = 0;
    for (const h of actors) {
      if (rows[rows.length - 1].length && used + 2 * half(h) > rowWidth) {
        rows.push([]);
        used = 0;
      }
      rows[rows.length - 1].push(h);
      used += 2 * half(h);
    }
    let y = spread * 0.6 + ACTOR_ROW_GAP;
    for (const row of rows) {
      const depth = Math.max(0, ...row.map((h) => Math.max(h.sunR, h.h / 2)));
      let x = -row.reduce((sum, h) => sum + 2 * half(h), 0) / 2;
      for (const h of row) {
        h.x = h.fx = x + half(h);
        h.y = h.fy = dir * (y + depth);
        x += 2 * half(h);
      }
      y += 2 * depth + ACTOR_ROW_GAP;
    }
  }
  for (const c of nodes) {
    if (c.kind !== "card") continue;
    const h = hubs.get(c.home);
    c.x = h.x + c.ox;
    c.y = h.y + c.oy;
  }
  return { nodes, links, spread };
}

function makeConfigure(spread) {
  return (sim, nodes, links) => {
    const cards = nodes.filter((n) => n.kind === "card");
    sim.force("link").distance((l) => l.source.ringR ?? 200).strength(0.35);
    sim.force("charge", forceManyBody().strength((n) => (n.kind === "card" ? -160 : 0)).distanceMax(420));
    sim.force("collide", forceCollide((n) => (n.kind === "actor" ? Math.max(n.sunR * 0.9, farLabelWidth(n) / 2 + 8) : 0)).strength(0.7));
    const band = (n) => (n.side === "M" ? -1 : n.side === "I" || n.side === "U" ? 1 : 0);
    sim.force("x", forceX(0).strength((n) => (n.kind === "actor" ? 0.1 : 0)));
    sim.force("y", forceY((n) => (n.kind === "actor" ? band(n) * (spread * 0.6 + n.sunR) : 0))
      .strength((n) => (n.kind === "actor" ? 0.14 : 0)));
    sim.force("rect", rectCollide(nodes, 12));
    sim.force("spokes", (alpha) => {
      for (const l of links) {
        const h = l.target, d = l.source;
        const vx = d.x - h.x, vy = d.y - h.y, len2 = vx * vx + vy * vy || 1;
        for (const c of cards) {
          if (c === d) continue;
          const t = Math.max(0, Math.min(1, ((c.x - h.x) * vx + (c.y - h.y) * vy) / len2));
          const dx = c.x - (h.x + t * vx), dy = c.y - (h.y + t * vy);
          const hw = c.w / 2 + 8, hh = c.h / 2 + 8;
          if (Math.abs(dx) >= hw || Math.abs(dy) >= hh) continue;
          const pen = Math.min(hw - Math.abs(dx), hh - Math.abs(dy));
          const nl = Math.sqrt(len2), nx = -vy / nl, ny = vx / nl;
          const side = Math.sign(dx * nx + dy * ny) || 1;
          c.vx += side * nx * pen * alpha * 0.6;
          c.vy += side * ny * pen * alpha * 0.6;
        }
      }
    });
    const hubById = new Map(nodes.filter((n) => n.kind !== "card").map((n) => [n.id, n]));
    sim.force("columns", (alpha) => {
      for (const c of cards) {
        if (!c.col) continue;
        const h = hubById.get(c.home);
        c.vx += (h.x + c.col.x - c.x) * alpha * 0.4;
        c.vy += (h.y + c.col.y - c.y) * alpha * 0.4;
      }
    });
    sim.alphaDecay(0.022);
    sim.finish = () => separateRects(nodes, 10);
  };
}

const linkClass = (l) => `tg-party-link g${l.group}`;

function edgeEnds(a, b) {
  return { x1: a.x, y1: a.y, x2: b.x, y2: b.y };
}

function labelPoint(sel, partner, labelW) {
  const dx = sel.x - partner.x, dy = sel.y - partner.y;
  const hw = partner.w / 2 + labelW / 2 + 6, hh = partner.h / 2 + 14;
  const t = Math.min(hw / (Math.abs(dx) || 1e-6), hh / (Math.abs(dy) || 1e-6), 0.5);
  return [partner.x + dx * t, partner.y + dy * t];
}
function RelationLines({ nodeById, edges }) {
  return (
    <g className="tg-relations">
      {edges.map(({ r, from, to, rejected, preview, ctx }) => {
        const a = nodeById.get(from), b = nodeById.get(to);
        if (!a || !b) return null;
        const tone = rejected ? "rejected" : TONE[r.label];
        const { x1, y1, x2, y2 } = edgeEnds(a, b);
        return (
          <g key={`${r.id}${preview ? "p" : ""}`} className={`tg-rel tone-${tone} ${ctx ? "ctx" : ""} ${preview ? "preview" : ""}`}>
            <line className="halo" x1={x1} y1={y1} x2={x2} y2={y2} />
            <line x1={x1} y1={y1} x2={x2} y2={y2} strokeDasharray={DASH[tone]} />
          </g>
        );
      })}
    </g>
  );
}
const ALONG = [0.5, 0.42, 0.58, 0.34, 0.66, 0.26, 0.74, 0.18, 0.82];
function placeLabels(edges, nodeById) {
  const boxes = [...nodeById.values()].filter((n) => n.w).map((n) => ({ x: n.x, y: n.y, w: n.w + 8, h: n.h + 8 }));
  const hit = (b) => boxes.some((o) => Math.abs(o.x - b.x) < (o.w + b.w) / 2 && Math.abs(o.y - b.y) < (o.h + b.h) / 2);
  return edges.map((e) => {
    const a = nodeById.get(e.from), b = nodeById.get(e.to);
    if (!a || !b) return null;
    const text = e.rejected ? "rejected" : LABEL_TEXT[e.r.label];
    const w = text.length * 7.4 + 18, h = 22;
    let spot = null;
    for (const t of ALONG) {
      const c = { x: b.x + (a.x - b.x) * t, y: b.y + (a.y - b.y) * t, w, h };
      if (!hit(c)) {
        spot = c;
        break;
      }
    }
    if (!spot) {
      const [x, y] = labelPoint(a, b, w);
      spot = { x, y, w, h };
    }
    boxes.push(spot);
    return { ...e, text, spot };
  });
}
function RelationLabels({ nodeById, edges, labelKeys }) {
  const labeled = edges.filter((e) => labelKeys.has(e.from) || labelKeys.has(e.to));
  return (
    <g className="tg-relations tg-labels">
      {placeLabels(labeled, nodeById).map((e) => {
        if (!e) return null;
        const { r, rejected, preview, text, spot, ctx } = e;
        const tone = rejected ? "rejected" : TONE[r.label];
        const w = spot.w, mx = spot.x, my = spot.y;
        return (
          <g key={`${r.id}${preview ? "p" : ""}`} className={`tg-rel tone-${tone} ${ctx ? "ctx" : ""} ${preview ? "preview" : ""}`}>
            <rect x={mx - w / 2} y={my - 11} width={w} height={22} rx={11} />
            <text x={mx} y={my} dy="0.35em" textAnchor="middle">{text}</text>
          </g>
        );
      })}
    </g>
  );
}

function outlineOf(nodes) {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const n of nodes) {
    const hw = (n.w || 2 * n.r || 20) / 2, hh = (n.h || 2 * n.r || 20) / 2;
    x0 = Math.min(x0, n.x - hw); x1 = Math.max(x1, n.x + hw);
    y0 = Math.min(y0, n.y - hh); y1 = Math.max(y1, n.y + hh);
  }
  if (!Number.isFinite(x0)) return { x: 0, y: 0, r: 300 };
  const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
  let r = 0;
  for (const n of nodes) {
    const hw = (n.w || 2 * n.r || 20) / 2, hh = (n.h || 2 * n.r || 20) / 2;
    r = Math.max(r, Math.hypot(Math.abs(n.x - cx) + hw, Math.abs(n.y - cy) + hh));
  }
  return { x: cx, y: cy, r: r + 30 };
}

function Outline({ nodeById, name }) {
  if (nodeById.size === 0) return null;
  const { x: cx, y: cy, r } = outlineOf([...nodeById.values()]);
  const noParty = [...nodeById.values()].some((n) => n.kind === "party")
    && ![...nodeById.values()].some((n) => n.kind === "card" && (n.side === "A" || n.side === "B"));
  return (
    <g className="tg-outline" aria-hidden="true">
      <defs>
        <radialGradient id="tg-soft">
          <stop offset="0%" className="soft-in" />
          <stop offset="70%" className="soft-mid" />
          <stop offset="100%" className="soft-out" />
        </radialGradient>
      </defs>
      <circle cx={cx} cy={cy} r={r} fill="url(#tg-soft)" />
      <text x={cx} y={cy - r - 18} textAnchor="middle">{name}</text>
      {noParty && <text className="tg-empty" x={0} y={0} dy="0.35em" textAnchor="middle">Neither party has statements in this layer.</text>}
    </g>
  );
}

/** One topic in one layer as a graph of statement cards around the actor hubs. */
export default function TopicGraph({ model, topicId, layer, selection, rejectedIds, onSelect, onZoomOut, enter, hub, onHub, notes = {}, onOpenUnit }) {
  const [opened, setOpened] = useState(() => ({ topicId, hubs: new Set() }));
  const openHubs = opened.topicId === topicId ? opened.hubs : EMPTY;
  const selectedUnit = selection?.layer === layer ? selection?.unitId : null;
  const keep = useMemo(() => {
    if (!selectedUnit) return EMPTY;
    const out = new Set([selectedUnit]);
    for (const r of crossPartyStatus(model, selectedUnit, layer).drawn) out.add(model.partnerOf(r, selectedUnit));
    for (const r of model.relationsOf(selectedUnit, layer, "context")) {
      if (r.label === "same_claim" || r.label === "contradicts") out.add(model.partnerOf(r, selectedUnit));
    }
    return out;
  }, [model, selectedUnit, layer]);
  const { nodes, links, spread } = useMemo(() => buildGraph(model, topicId, layer, openHubs, keep), [model, topicId, layer, openHubs, keep]);
  const nodeIds = useMemo(() => new Set(nodes.map((n) => n.id)), [nodes]);
  const nFolded = nodes.reduce((s, n) => s + (n.folded || 0), 0);
  const toggleFold = useCallback((hubId) => setOpened((cur) => {
    const hubs = new Set(cur.topicId === topicId ? cur.hubs : []);
    if (hubId === null) return { topicId, hubs: new Set() };
    if (hubId === ALL_HUBS) {
      for (const it of model.layerUnits(topicId, layer, true)) if (foldable(model, it)) hubs.add(hubOf(it));
      return { topicId, hubs };
    }
    if (hubs.has(hubId)) hubs.delete(hubId);
    else hubs.add(hubId);
    return { topicId, hubs };
  }), [model, topicId, layer]);
  const configure = useMemo(() => makeConfigure(spread), [spread]);
  const enterFrom = useMemo(() => (enter ? { circle: enter } : undefined), [enter]);
  const [hoverKey, setHoverKey] = useState(null);
  const onHover = useCallback((n) => setHoverKey(n?.kind === "card" ? n.id : null), []);

  const selectedKey = selection?.unitId && selection.layer === layer ? `${selection.unitId}@${layer}` : null;
  const target = useCallback((unitId) => {
    const key = `${unitId}@${layer}`;
    if (nodeIds.has(key)) return key;
    const hubId = `actor:${model.unitById.get(unitId)?.described_party}`;
    return nodeIds.has(hubId) ? hubId : key;
  }, [nodeIds, model, layer]);
  const edgesOf = useCallback((key, preview) => {
    const unitId = key.split("@")[0];
    const status = crossPartyStatus(model, unitId, layer);
    const context = model.relationsOf(unitId, layer, "context").filter((r) => r.label === "same_claim" || r.label === "contradicts");
    return {
      edges: [
        ...status.drawn.map((r) => ({
          r, from: key, to: target(model.partnerOf(r, unitId)), rejected: rejectedIds.has(r.id), preview,
        })),
        ...context.map((r) => ({
          r, from: key, to: target(model.partnerOf(r, unitId)), rejected: rejectedIds.has(r.id), preview, ctx: true,
        })),
      ],
      undecided: new Set(status.undecided.map((r) => `${model.partnerOf(r, unitId)}@${layer}`)),
    };
  }, [model, layer, rejectedIds, target]);
  const { edges, undecided } = useMemo(
    () => (selectedKey ? edgesOf(selectedKey, false) : { edges: [], undecided: new Set() }),
    [selectedKey, edgesOf],
  );
  const [allRel, setAllRel] = useState(true);
  const shownEdges = useMemo(() => {
    if (allRel) {
      const seen = new Set();
      const out = [];
      for (const n of nodes) {
        if (n.kind !== "card" || (n.side !== "A" && n.side !== "B")) continue;
        for (const e of edgesOf(n.id, false).edges) {
          if ((e.ctx || n.side === "A") && !seen.has(e.r.id)) seen.add(e.r.id) && out.push(e);
        }
      }
      return out;
    }
    return hoverKey && hoverKey !== selectedKey ? [...edges, ...edgesOf(hoverKey, true).edges] : edges;
  }, [allRel, nodes, edges, hoverKey, selectedKey, edgesOf]);

  const related = useCallback((id) => {
    const out = new Set();
    if (id.startsWith("p:") || id.startsWith("actor:")) {
      for (const l of links) if (l.target === id) out.add(l.source);
      return out;
    }
    for (const l of links) if (l.source === id) out.add(l.target);
    const rel = edgesOf(id, false);
    for (const e of rel.edges) out.add(e.to);
    for (const p of rel.undecided) out.add(p);
    return out;
  }, [links, edgesOf]);

  const [group, setGroup] = useState(null);
  const highlight = useMemo(() => {
    if (!group && !hub) return null;
    const set = new Set();
    for (const n of nodes) {
      if (group && n.side === group) set.add(n.id);
      if (hub && (n.id === hub || links.some((l) => l.source === n.id && l.target === hub))) set.add(n.id);
    }
    return set;
  }, [group, hub, nodes, links]);

  const partyName = (side) => model.actorName(model.data.parties[side]);

  const renderNode = useCallback((n) => {
    if (n.kind === "party") {
      return (
        <g className={`tg-party ${hub === n.id ? "on" : ""}`}>
          <circle r={n.r} className={`tg-party-node s${n.side}`} />
          <text className="tg-party-letter" dy="0.35em" textAnchor="middle">{n.side}</text>
          <text className="tg-party-name" y={n.r + 16} textAnchor="middle">{partyName(n.side)} <tspan className="tg-count">{n.n}</tspan></text>
        </g>
      );
    }
    if (n.kind === "actor") {
      return (
        <g className={`tg-sun g${n.side} ${hub === n.id ? "on" : ""} ${n.folded ? "folded" : ""}`}>
          <circle r={n.r} />
          <text className="tg-sun-name" y={n.r + 16} textAnchor="middle">
            {hubName(model, n.actor)} <tspan className="tg-count">{n.n}</tspan>
          </text>
          {n.folded > 0 && (
            <text className="tg-sun-folded" y={n.r + 40} textAnchor="middle">
              {n.folded} folded{n.flagged ? ` · ⚑ ${n.flagged}` : ""} · click to show
            </text>
          )}
        </g>
      );
    }
    const u = n.unit;
    const status = crossPartyStatus(model, u.id, layer);
    const isParty = n.side === "A" || n.side === "B";
    const sel = n.id === selectedKey;
    return (
      <g className={`tg-card side${n.side} ${sel ? "sel" : ""} ${undecided.has(n.id) ? "undecided-partner" : ""} ${n.linked ? "linked" : ""}`}>
        <foreignObject x={-n.w / 2} y={-n.h / 2} width={n.w} height={n.h}>
          <div className="gcard" xmlns="http://www.w3.org/1999/xhtml">
            {n.linked && (
              <div className="gcard-from">
                Ghost · belongs to{" "}
                <button type="button" className="linkish" onPointerDown={(e) => e.stopPropagation()}
                  onClick={(e) => { e.stopPropagation(); onOpenUnit(u); }}>
                  {model.topicById.get(u.topic)?.name} →
                </button>
              </div>
            )}
            {!isParty && <div className="gcard-who">{hubName(model, u.described_party)}</div>}
            {n.lead && <div className="gcard-lead" title="The sentence before, for context. Not part of the statement.">…{n.lead}</div>}
            <div className="gcard-text big">{displayText(u)}</div>
            <div className="gcard-meta">
              {layer === UNCLEAR && <span className="mini">{unclearReason(u)}</span>}
              {layer === ALL && <span className="mini">{typeWords(u)}</span>}
              {u.flags.length > 0 && <span className="mini flag">⚑ {u.flags.length}</span>}
              {notes[unitNoteKey(u)] && <span className="mini note" title={notes[unitNoteKey(u)].text}>note</span>}
              {isParty && status.drawn.length > 0 && <span className="mini rel">{status.drawn.length} rel.</span>}
              {isParty && status.undecided.length > 0 && <span className="mini undecided">{status.undecided.length} undecided</span>}
              {isParty && status.kind === "none_identified" && <span className="mini none">no relation</span>}
            </div>
          </div>
        </foreignObject>
      </g>
    );
  }, [model, layer, selectedKey, undecided, hub, onSelect, notes, onOpenUnit]);

  const nodeLabel = useCallback((n) => {
    if (n.kind === "party") return `${partyName(n.side)}, ${n.n} statements`;
    if (n.kind === "actor") return `${hubName(model, n.actor)}, ${n.n} statements${n.folded ? `, ${n.folded} folded` : ""}`;
    return `${{ A: "A", B: "B", I: "Involved actor", M: "Media", U: "Unclear" }[n.side]} statement: ${n.unit.text}`;
  }, [model]);

  const onNodeClick = useCallback((n) => {
    if (n.kind === "party" || n.kind === "actor") {
      if (n.folded) {
        toggleFold(n.id);
        onHub(n.id);
        return;
      }
      onHub(hub === n.id ? null : n.id);
      return;
    }
    onSelect(n.id === selectedKey ? null : { unitId: n.unit.id, layer });
  }, [onSelect, onHub, hub, selectedKey, layer, toggleFold]);

  const topicName = model.topicById.get(topicId)?.name;
  const labelKeys = useMemo(() => new Set([selectedKey, hoverKey].filter(Boolean)), [selectedKey, hoverKey]);
  const overlayProps = useMemo(() => ({ edges: shownEdges, name: topicName, labelKeys }), [shownEdges, topicName, labelKeys]);
  const onBackgroundClick = useCallback(() => {
    setGroup(null);
    onHub(null);
    onSelect(null);
  }, [onSelect, onHub]);

  return (
    <div className="tg-wrap">
      <ForceGraph
        nodes={nodes}
        links={links}
        configure={configure}
        linkClass={linkClass}
        Overlay={RelationLines}
        Underlay={Outline}
        onZoomOut={onZoomOut}
        outlineOf={outlineOf}
        enterFrom={enterFrom}
        seedKey={`${topicId}|${layer}`}
        TopOverlay={RelationLabels}
        overlayProps={overlayProps}
        renderNode={renderNode}
        related={related}
        focusId={selectedKey}
        highlight={highlight}
        dim={!!group}
        onNodeClick={onNodeClick}
        nodeLabel={nodeLabel}
        ariaLabel={`${layerName(layer)} graph`}
        minFitScale={0.3}
        lodScale={0.6}
        onHover={onHover}
        onBackgroundClick={onBackgroundClick}
        bottomPad={50}
      />
      <div className="legend tg-legend">
        {[["A", partyName("A")], ["B", partyName("B")], ["I", "involved"], ["M", "media"]].map(([g, label]) => (
          <button key={g} type="button" className={`lg-item ${group === g ? "on" : ""}`} aria-pressed={group === g}
            onClick={() => setGroup((cur) => (cur === g ? null : g))}>
            <Glyph side={g} /> {label}
          </button>
        ))}
        {(nFolded > 0 || openHubs.size > 0) && (
          <button type="button" className={`lg-item ${nFolded ? "on" : ""}`} aria-pressed={nFolded > 0}
            title="Statements of other actors start folded behind their hub. Click a hub to show them."
            onClick={() => toggleFold(nFolded ? ALL_HUBS : null)}>
            {nFolded ? `others folded (${nFolded})` : "fold others"}
          </button>
        )}
        <button type="button" className={`lg-item ${allRel ? "on" : ""}`} aria-pressed={allRel} onClick={() => setAllRel((v) => !v)}>
          all relations
        </button>
        {nodes.some((n) => n.linked) && (
          <span title="A statement of another topic, shown here because it is linked to a statement in this topic. It counts only in its own topic.">
            <svg width="22" height="14" aria-hidden="true"><rect className="lg-ghost" x="1" y="1" width="20" height="12" rx="3" /></svg> ghost: belongs to another topic
          </span>
        )}
        <span><svg width="26" height="10" aria-hidden="true"><line className="lg tone-agree" x1="1" y1="5" x2="25" y2="5" /></svg> agree</span>
        <span><svg width="26" height="10" aria-hidden="true"><line className="lg tone-conflict" x1="1" y1="5" x2="25" y2="5" strokeDasharray={DASH.conflict} /></svg> conflict</span>
        <span><svg width="26" height="10" aria-hidden="true"><line className="lg tone-differ" x1="1" y1="5" x2="25" y2="5" strokeDasharray={DASH.differ} /></svg> different preferences</span>
        {layer === "fact" && (
          <span><svg width="26" height="10" aria-hidden="true"><line className="lg ctx-line" x1="1" y1="5" x2="25" y2="5" /></svg> checked against context</span>
        )}
      </div>
    </div>
  );
}

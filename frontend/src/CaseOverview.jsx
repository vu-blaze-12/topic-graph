import { memo, useCallback, useMemo, useRef, useState } from "react";
import { forceX, forceY } from "d3-force";
import { GROUP_NAME, TIER_NAMES, cleanDocName, isReview } from "./api.js";
import ForceGraph from "./ForceGraph.jsx";
import OverviewPanels from "./OverviewPanels.jsx";
import { Glyph } from "./shapes.jsx";

const topicRadius = (n) => 26 + 9 * Math.sqrt(n);
const NAME_LINE = 20;
function nameLines(name) {
  if (name.length <= NAME_LINE) return [name];
  const words = name.split(" ");
  let best = [name], bestW = Infinity;
  for (let i = 1; i < words.length; i++) {
    const a = words.slice(0, i).join(" "), b = words.slice(i).join(" ");
    const w = Math.max(a.length, b.length);
    if (w < bestW) [best, bestW] = [[a, b], w];
  }
  return best;
}
const short = (text, max) => (text.length > max ? text.slice(0, max - 1) + "…" : text);

const MC = { w: 12, h: 8, gap: 2, pad: 3, band: 6 };
function miniPanel(units, side) {
  const ncol = Math.max(1, Math.ceil(Math.sqrt(units.length * 1.3)));
  const rows = Math.ceil(units.length / ncol);
  return { units, side, ncol, w: ncol * (MC.w + MC.gap) - MC.gap + 2 * MC.pad, h: rows * (MC.h + MC.gap) - MC.gap + 2 * MC.pad };
}
function miniPlace(p, x, y, pos) {
  p.x = x;
  p.y = y;
  p.units.forEach((u, i) => {
    const c = i % p.ncol, r = Math.floor(i / p.ncol);
    pos.set(u.id, { x: x + MC.pad + c * (MC.w + MC.gap) + MC.w / 2, y: y + MC.pad + r * (MC.h + MC.gap) + MC.h / 2 });
  });
}
function miniBand(panels, width, startY, dir, pos) {
  const rows = [];
  for (const p of [...panels].sort((a, b) => b.h - a.h)) {
    const row = rows[rows.length - 1];
    if (row && row.w + MC.gap * 2 + p.w <= width) {
      row.items.push(p);
      row.w += MC.gap * 2 + p.w;
      row.h = Math.max(row.h, p.h);
    } else rows.push({ items: [p], w: p.w, h: p.h });
  }
  let y = startY;
  for (const row of rows) {
    let x = -row.w / 2;
    for (const p of row.items) {
      miniPlace(p, x, dir < 0 ? y - p.h : y, pos);
      x += p.w + MC.gap * 2;
    }
    y += dir * (row.h + MC.gap * 2);
  }
}
function miniLayout(units, groupOf, R) {
  const pos = new Map();
  const side = (u) => groupOf(u) || "U";
  const a = units.filter((u) => side(u) === "A"), b = units.filter((u) => side(u) === "B");
  const panels = [];
  let midH = 0, midW = 0;
  if (a.length || b.length) {
    const pa = a.length ? miniPanel(a, "A") : null, pb = b.length ? miniPanel(b, "B") : null;
    midH = Math.max(pa?.h || 0, pb?.h || 0);
    if (pa) { miniPlace(pa, -MC.band / 2 - pa.w, -pa.h / 2, pos); panels.push(pa); }
    if (pb) { miniPlace(pb, MC.band / 2, -pb.h / 2, pos); panels.push(pb); }
    midW = (pa?.w || 0) + (pb?.w || 0) + MC.band;
  }
  const byActor = new Map();
  for (const u of units) {
    const s = side(u);
    if (s === "A" || s === "B") continue;
    const k = s === "U" ? "unclear" : u.described_party;
    if (!byActor.has(k)) byActor.set(k, []);
    byActor.get(k).push(u);
  }
  const ctx = [...byActor.values()].map((us) => miniPanel(us, side(us[0])));
  panels.push(...ctx);
  const area = ctx.reduce((s, p) => s + p.w * p.h, 0);
  const width = Math.max(midW, Math.sqrt(area * 1.4), MC.w * 4);
  miniBand(ctx.filter((p) => p.side === "M"), width, -midH / 2 - (midH ? MC.band : 0), -1, pos);
  miniBand(ctx.filter((p) => p.side !== "M"), width, midH / 2 + (midH ? MC.band : 0), 1, pos);
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const p of panels) {
    x0 = Math.min(x0, p.x); y0 = Math.min(y0, p.y);
    x1 = Math.max(x1, p.x + p.w); y1 = Math.max(y1, p.y + p.h);
  }
  const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
  const k = (R - 7) / (Math.hypot(x1 - x0, y1 - y0) / 2 || 1);
  const out = new Map();
  for (const [id, p] of pos) out.set(id, { x: (p.x - cx) * k, y: (p.y - cy) * k, w: MC.w * k, h: MC.h * k });
  const boxes = panels.map((p) => ({ side: p.side, x: (p.x - cx) * k, y: (p.y - cy) * k, w: p.w * k, h: p.h * k }));
  return { pos: out, boxes };
}
const DOC_LINE = 22;
function docLines(d) {
  const words = cleanDocName(d.name).split(" ");
  const lines = [""];
  for (const w of words) {
    const cur = lines[lines.length - 1];
    if (!cur || (cur + " " + w).length <= DOC_LINE) lines[lines.length - 1] = cur ? `${cur} ${w}` : w;
    else if (lines.length < 2) lines.push(w);
    else {
      lines[1] = short(`${lines[1]} ${w}`, DOC_LINE);
      break;
    }
  }
  return lines;
}
const docWidth = (d) => Math.max(...docLines(d).map((l) => l.length)) * 6.1 + 34;

function seedByIssue(topics) {
  const issues = new Map();
  for (const t of topics) {
    const k = t.topic.issue ?? `t${t.id}`;
    if (!issues.has(k)) issues.set(k, []);
    issues.get(k).push(t);
  }
  const groups = [...issues.values()].map((m) => ({ m, area: m.reduce((a, t) => a + (t.r + 30) ** 2, 0) }))
    .sort((a, b) => b.area - a.area);
  const total = groups.reduce((a, g) => a + g.area, 0);
  const R = Math.sqrt(total) * 0.62;
  let angle = 0;
  for (const g of groups) {
    const share = (g.area / total) * 2 * Math.PI;
    const mid = angle + share / 2;
    angle += share;
    const cx = R * Math.cos(mid), cy = R * Math.sin(mid);
    const local = Math.sqrt(g.area) * 0.55;
    g.m.sort((a, b) => b.r - a.r).forEach((t, i) => {
      const a = i * 2.39996;
      const d = i === 0 ? 0 : local * Math.sqrt(i / g.m.length);
      t.x = cx + d * Math.cos(a);
      t.y = cy + d * Math.sin(a);
    });
  }
}

function buildGraph(model) {
  const nodes = [];
  const links = [];
  for (const t of model.topics) {
    const lines = nameLines(t.name);
    nodes.push({
      id: `t:${t.id}`, kind: "topic", r: topicRadius(t.units.length), topic: t, flagged: model.attributionFlags(t.id),
      noParty: model.mix(t.id).A + model.mix(t.id).B === 0,
      lines, lw: Math.max(...lines.map((l) => l.length)) * 7.2 + 8, lh: lines.length * 16 + 6,
    });
  }
  const perDocTopic = new Map();
  const offsets = new Map();
  const boxesOf = new Map();
  for (const t of model.topics) {
    const members = t.units.map((id) => model.unitById.get(id)).filter(Boolean);
    const groupOf = (u) => (isReview(u) ? null : model.groupOf(u));
    const { pos, boxes } = miniLayout(members, groupOf, topicRadius(t.units.length));
    for (const [id, p] of pos) offsets.set(id, p);
    boxesOf.set(t.id, boxes);
  }
  for (const n of nodes) if (n.kind === "topic") n.boxes = boxesOf.get(n.topic.id) || null;
  seedByIssue(nodes.filter((n) => n.kind === "topic"));
  for (const u of model.data.units) {
    if (!u.topic || u.topic === model.noTopic?.id) continue;
    const o = offsets.get(u.id) || { x: 0, y: 0 };
    const home = nodes.find((n) => n.id === `t:${u.topic}`);
    nodes.push({ id: `u:${u.id}`, kind: "unit", r: 3.6, unit: u, home: `t:${u.topic}`, group: model.groupOf(u), drag: false, ox: o.x, oy: o.y,
      cw: o.w, ch: o.h, x: (home?.x ?? 0) + o.x, y: (home?.y ?? 0) + o.y });
    links.push({ source: `u:${u.id}`, target: `t:${u.topic}`, kind: "member" });
    const k = `${u.doc}|${u.topic}`;
    perDocTopic.set(k, (perDocTopic.get(k) || 0) + 1);
  }
  for (const d of model.data.documents) {
    const lines = docLines(d);
    nodes.push({ id: `d:${d.id}`, kind: "doc", w: docWidth(d), h: lines.length > 1 ? 36 : 24, doc: d, lines });
  }
  for (const [k, count] of perDocTopic) {
    const [doc, topic] = k.split("|");
    links.push({ source: `d:${doc}`, target: `t:${topic}`, kind: "source", count });
  }

  const unitsOfTopic = new Map(), unitsOfDoc = new Map();
  for (const u of model.data.units) {
    if (!u.topic) continue;
    if (!unitsOfTopic.has(u.topic)) unitsOfTopic.set(u.topic, []);
    unitsOfTopic.get(u.topic).push(u);
    if (!unitsOfDoc.has(u.doc)) unitsOfDoc.set(u.doc, []);
    unitsOfDoc.get(u.doc).push(u);
  }
  const cache = new Map();
  const related = (id) => {
    if (cache.has(id)) return cache.get(id);
    const out = new Set();
    const kind = id[0], key = id.slice(2);
    if (kind === "t") for (const u of unitsOfTopic.get(key) || []) out.add(`u:${u.id}`).add(`d:${u.doc}`);
    if (kind === "d") for (const u of unitsOfDoc.get(key) || []) out.add(`u:${u.id}`).add(`t:${u.topic}`);
    if (kind === "u") {
      const u = model.unitById.get(key);
      out.add(`t:${u.topic}`).add(`d:${u.doc}`);
    }
    cache.set(id, out);
    return out;
  };
  return { nodes, links, related };
}

function IssueAreas({ nodeById }) {
  const issues = new Map();
  for (const n of nodeById.values()) {
    if (n.kind !== "topic" || n.topic.issue == null) continue;
    if (!issues.has(n.topic.issue)) issues.set(n.topic.issue, []);
    issues.get(n.topic.issue).push(n);
  }
  return (
    <g className="ov-issues">
      {[...issues].filter(([, m]) => m.length > 1).map(([issue, m]) => {
        const joined = [m[0]], bands = [];
        const rest = m.slice(1);
        while (rest.length) {
          let best = null;
          for (const a of joined) {
            for (const b of rest) {
              const d = Math.hypot(a.x - b.x, a.y - b.y) - a.r - b.r;
              if (!best || d < best.d) best = { a, b, d };
            }
          }
          bands.push(best);
          joined.push(best.b);
          rest.splice(rest.indexOf(best.b), 1);
        }
        return (
          <g key={issue} className="ov-issue">
            {bands.map(({ a, b }) => (
              <line key={`${a.id}-${b.id}`} x1={a.x} y1={a.y} x2={b.x} y2={b.y} strokeWidth={Math.min(a.r, b.r) * 1.6} />
            ))}
            {m.map((t) => <circle key={t.id} cx={t.x} cy={t.y} r={t.r + 14} />)}
          </g>
        );
      })}
    </g>
  );
}

function configure(sim, nodes, links) {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const topics = nodes.filter((n) => n.kind === "topic");
  const docs = nodes.filter((n) => n.kind === "doc");
  const units = nodes.filter((n) => n.kind === "unit");
  const docTopics = new Map(docs.map((d) => [d.id, []]));
  const idOf = (end) => (typeof end === "object" ? end.id : end);
  for (const l of links) if (l.kind === "source") docTopics.get(idOf(l.source)).push({ t: idOf(l.target), w: l.count });

  sim.force("link").distance(0).strength(0);
  sim.force("x", forceX(0).strength((n) => (n.kind === "topic" ? 0.03 : 0)));
  sim.force("y", forceY(0).strength((n) => (n.kind === "topic" ? 0.03 : 0)));
  const issues = new Map();
  for (const t of topics) {
    if (t.topic.issue == null) continue;
    if (!issues.has(t.topic.issue)) issues.set(t.topic.issue, []);
    issues.get(t.topic.issue).push(t);
  }
  sim.force("issues", (alpha) => {
    for (const members of issues.values()) {
      if (members.length < 2) continue;
      const cx = members.reduce((a, t) => a + t.x, 0) / members.length;
      const cy = members.reduce((a, t) => a + t.y, 0) / members.length;
      for (const t of members) {
        t.vx += (cx - t.x) * alpha * 0.12;
        t.vy += (cy - t.y) * alpha * 0.12;
      }
    }
  });

  const settleTicks = Math.ceil(Math.log(sim.alphaMin()) / Math.log(1 - sim.alphaDecay()));
  let ex = 300, ey = 300, ticks = 0, ox = 0, oy = 0;
  sim.force("ringSize", () => {
    const settled = ticks++ > settleTicks;
    if (!topics.length) return;
    if (!settled) {
      ox = topics.reduce((a, t) => a + t.x, 0) / topics.length;
      oy = topics.reduce((a, t) => a + t.y, 0) / topics.length;
    }
    let nx = 0, ny = 0;
    for (const t of topics) {
      nx = Math.max(nx, Math.abs(t.x - ox) + t.r);
      ny = Math.max(ny, Math.abs(t.y - oy) + t.r + t.lh);
    }
    const k = Math.max(1, ...topics.map((t) => Math.hypot((Math.abs(t.x - ox) + t.r) / nx, (Math.abs(t.y - oy) + t.r + t.lh) / ny)));
    nx *= k;
    ny *= k;
    [ex, ey] = settled ? [Math.max(ex, nx), Math.max(ey, ny)] : [nx, ny];
  });
  const onEllipse = (ux, uy, w) => {
    const ax = ex + 64 + w / 2, ay = ey + 64;
    const k = 1 / Math.sqrt((ux / ax) ** 2 + (uy / ay) ** 2);
    return [ox + ux * k, oy + uy * k];
  };
  const ellipseRadius = (ang, w) => {
    const ax = ex + 64 + w / 2, ay = ey + 64;
    return 1 / Math.sqrt((Math.cos(ang) / ax) ** 2 + (Math.sin(ang) / ay) ** 2);
  };
  const along = (d, ang) => d.w * Math.abs(Math.sin(ang)) + d.h * Math.abs(Math.cos(ang)) + 14;
  sim.force("docsOnEllipse", () => {
    const items = docs.map((d) => {
      let cx = 0, cy = 0, w = 0;
      for (const { t, w: k } of docTopics.get(d.id)) {
        const tn = byId.get(t);
        cx += tn.x * k;
        cy += tn.y * k;
        w += k;
      }
      const ang = w ? Math.atan2(cy / w - oy, cx / w - ox) : Math.atan2(d.y - oy, d.x - ox);
      return { d, ang };
    });
    items.sort((p, q) => p.ang - q.ang);
    for (let iter = 0; iter < 60; iter++) {
      let moved = false;
      for (let i = 0; i < items.length; i++) {
        const p = items[i], q = items[(i + 1) % items.length];
        const gap = q.ang - p.ang + (i === items.length - 1 ? 2 * Math.PI : 0);
        const mid = p.ang + gap / 2;
        const need = (along(p.d, p.ang) + along(q.d, q.ang)) / 2 / ellipseRadius(mid, (p.d.w + q.d.w) / 2);
        if (gap < need) {
          const push = (need - gap) / 2;
          p.ang -= push;
          q.ang += push;
          moved = true;
        }
      }
      if (!moved) break;
    }
    for (const { d, ang } of items) {
      [d.x, d.y] = onEllipse(Math.cos(ang), Math.sin(ang), d.w);
      d.vx = 0;
      d.vy = 0;
    }
  });

  sim.force("separate", (alpha) => {
    for (let i = 0; i < topics.length; i++) {
      for (let j = i + 1; j < topics.length; j++) {
        const a = topics[i], b = topics[j];
        const apart = a.topic.issue != null && a.topic.issue !== b.topic.issue ? 50 : 0;
        const min = a.r + b.r + 64 + apart;
        push(a, b, min, alpha);
        const dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1, gap = a.r + b.r + 40 + apart;
        if (d < gap) {
          const k = (gap - d) / d / 2;
          a.x -= dx * k; a.y -= dy * k;
          b.x += dx * k; b.y += dy * k;
        }
      }
    }
  });
  const label = (t) => ({ x0: t.x - t.lw / 2, x1: t.x + t.lw / 2, y0: t.y - t.r - 4 - t.lh, y1: t.y - t.r - 4 });
  sim.force("labels", (alpha) => {
    for (const a of topics) {
      const la = label(a);
      for (const b of topics) {
        if (a === b) continue;
        const cx = Math.max(la.x0, Math.min(b.x, la.x1)), cy = Math.max(la.y0, Math.min(b.y, la.y1));
        const d = Math.hypot(b.x - cx, b.y - cy);
        if (d < b.r + 6) {
          const k = ((b.r + 6 - d) / (d || 1)) * Math.max(alpha, 0.05) * 0.5;
          a.x -= (b.x - cx) * k;
          a.y -= (b.y - cy) * k;
          b.x += (b.x - cx) * k;
          b.y += (b.y - cy) * k;
        }
        if (a.id < b.id) {
          const lb = label(b);
          const ox = Math.min(la.x1, lb.x1) - Math.max(la.x0, lb.x0);
          const oy = Math.min(la.y1, lb.y1) - Math.max(la.y0, lb.y0);
          if (ox > 0 && oy > 0) {
            const dir = Math.sign(b.x - a.x || 1);
            a.x -= (dir * ox) / 2;
            b.x += (dir * ox) / 2;
          }
        }
      }
    }
  });
  sim.force("dots", () => {
    for (const u of units) {
      const t = byId.get(u.home);
      u.x = t.x + u.ox;
      u.y = t.y + u.oy;
      u.vx = 0;
      u.vy = 0;
    }
  });
  sim.alphaDecay(0.03);
}

function push(a, b, min, alpha, onlyB = false) {
  const dx = b.x - a.x, dy = b.y - a.y;
  const d = Math.hypot(dx, dy) || 1;
  if (d >= min) return;
  const k = ((min - d) / d) * alpha * 0.5;
  if (!onlyB) {
    a.vx -= dx * k;
    a.vy -= dy * k;
  }
  b.vx += dx * k * (onlyB ? 2 : 1);
  b.vy += dy * k * (onlyB ? 2 : 1);
}

const BENDS = [0, 0.15, -0.15, 0.3, -0.3, 0.5, -0.5, 0.75, -0.75];
function routeLink(l, nodes) {
  const a = l.source, t = l.target;
  const dx = t.x - a.x, dy = t.y - a.y;
  const len = Math.hypot(dx, dy) || 1;
  const px = -dy / len, py = dx / len;
  const mx = (a.x + t.x) / 2, my = (a.y + t.y) / 2;
  const obstacles = nodes.filter((o) => o.kind === "topic" && o !== t
    && Math.hypot(o.x - mx, o.y - my) < len + o.r);
  let best = null;
  for (const b1 of BENDS) {
    for (const b2 of BENDS) {
      const c1x = a.x + dx / 3 + px * b1 * len, c1y = a.y + dy / 3 + py * b1 * len;
      const c2x = a.x + (2 * dx) / 3 + px * b2 * len, c2y = a.y + (2 * dy) / 3 + py * b2 * len;
      const ux = c2x - t.x, uy = c2y - t.y, ul = Math.hypot(ux, uy) || 1;
      if (ul < t.r + 4) continue;
      const ex = t.x + (ux / ul) * t.r, ey = t.y + (uy / ul) * t.r;
      let cost = (Math.abs(b1) + Math.abs(b2)) * 4 + Math.abs(b1 - b2) * 2;
      if (best && cost >= best.cost) continue;
      for (const o of obstacles) {
        for (let i = 1; i < 20; i++) {
          const s = i / 20, v = 1 - s;
          const x = v * v * v * a.x + 3 * v * v * s * c1x + 3 * v * s * s * c2x + s * s * s * ex;
          const y = v * v * v * a.y + 3 * v * v * s * c1y + 3 * v * s * s * c2y + s * s * s * ey;
          const d = Math.hypot(x - o.x, y - o.y);
          if (d < o.r + 6) cost += (o.r + 6 - d) * 2;
        }
        if (best && cost >= best.cost) break;
      }
      if (!best || cost < best.cost) best = { cost, d: `M${a.x},${a.y}C${c1x},${c1y} ${c2x},${c2y} ${ex},${ey}` };
    }
  }
  if (!best) {
    const ex = t.x - (dx / len) * t.r, ey = t.y - (dy / len) * t.r;
    return `M${a.x},${a.y}L${ex},${ey}`;
  }
  return best.d;
}

const linkClass = (l) => (l.kind === "source" ? "ov-link" : null);
const linkWidth = (l) => (l.kind === "source" ? 0.8 + Math.log2(1 + l.count) * 0.9 : undefined);

function previewStyle(at) {
  const { rect, frame } = at;
  const W = 360, gap = 12;
  const right = rect.right - frame.left + gap;
  const left = right + W > frame.width ? Math.max(8, rect.left - frame.left - gap - W) : right;
  const top = Math.min(Math.max(8, rect.top - frame.top), frame.height - 220);
  return { left, top, right: "auto" };
}

function Preview({ model, node, at }) {
  if (!node) return null;
  const style = previewStyle(at);
  if (node.kind === "topic") {
    const t = node.topic;
    const m = model.mix(t.id);
    const say = (side) => t.units.map((id) => model.unitById.get(id)).filter((u) => u && model.groupOf(u) === side).slice(0, 2);
    const partyDocs = (side) => {
      const us = t.units.map((id) => model.unitById.get(id)).filter((u) => u && u.described_party === model.data.parties[side]);
      const n = model.docCount(us);
      return us.length ? ` (${n} document${n === 1 ? "" : "s"})` : "";
    };
    return (
      <div className="ov-preview" style={style}>
        <strong>{t.name}</strong>
        <span className="muted small">
          {model.actorName(model.data.parties.A)} {m.A}{partyDocs("A")} · {model.actorName(model.data.parties.B)} {m.B}{partyDocs("B")} · involved {m.I} · media {m.M}
        </span>
        {["A", "B"].flatMap((side) => say(side).map((u) => (
          <span key={u.id} className="pv-line"><Glyph side={side} /> {short(u.text, 140)}</span>
        )))}
        {node.flagged > 0 && (
          <span className="pv-flags">
            ⚑ {node.flagged} statement{node.flagged > 1 ? "s" : ""} with unclear attribution or type to check.

          </span>
        )}
      </div>
    );
  }
  if (node.kind === "doc") {
    const d = node.doc;
    const n = model.data.units.filter((u) => u.doc === d.id).length;
    return (
      <div className="ov-preview" style={style}>
        <strong>{cleanDocName(d.name)}</strong>
        <span className="muted small">Author: {model.authorName(d.source_owner)} · {n} statements</span>
        {d.provenance && <span className="small">{d.provenance}</span>}
      </div>
    );
  }
  const u = node.unit;
  return (
    <div className="ov-preview" style={style}>
      <span className="muted small">
        {node.group && <Glyph side={node.group} />} {model.actorName(u.described_party)} · {model.topicById.get(u.topic)?.name}
      </span>
      <span>{u.text}</span>
    </div>
  );
}

const zoomInto = (n) => n.kind === "topic";

/** The case map: topic bubbles grouped by issue, with the documents around them. */
function CaseOverview({ model, from, actor, hoverTopic, onActor, onProfile, staleRejections, onOpenTopic, onOpenDocument, us = "A" }) {
  const { nodes, links, related } = useMemo(() => buildGraph(model), [model]);
  const enterFrom = useMemo(() => (from ? { id: `t:${from.topicId}`, circle: from.circle } : undefined), [from]);
  const actorSet = useMemo(() => {
    if (!actor) return null;
    const set = new Set();
    for (const u of model.data.units) {
      if (u.described_party !== actor || !u.topic) continue;
      set.add(`u:${u.id}`).add(`t:${u.topic}`).add(`d:${u.doc}`);
    }
    return set;
  }, [model, actor]);
  const highlight = useMemo(
    () => (hoverTopic ? new Set([`t:${hoverTopic}`, ...related(`t:${hoverTopic}`)]) : actorSet),
    [hoverTopic, related, actorSet],
  );
  const [hover, setHoverState] = useState(null);
  const wrapRef = useRef(null);
  const setHover = useCallback((n, rect) => {
    const frame = wrapRef.current?.getBoundingClientRect();
    setHoverState(n && rect && frame ? { node: n, rect, frame } : null);
  }, []);
  const [panel, setPanel] = useState(null);
  const onBackgroundClick = useCallback(() => {
    if (panel) setPanel(null);
    else if (actor) onActor(actor);
  }, [panel, actor, onActor]);

  const renderNode = useCallback((n) => {
    if (n.kind === "topic") {
      return (
        <g className="ov-topic">
          <circle className={`ov-topic-circle ${n.noParty ? "no-party" : ""}`} r={n.r} />
          {n.boxes?.map((b, i) => (
            <rect key={i} className={`ov-mini-panel g${b.side}`} x={b.x} y={b.y} width={b.w} height={b.h} rx={Math.min(4, b.w / 6)} />
          ))}
          {n.flagged > 0 && (
            <g className="flagbadge" transform={`translate(${n.r * 0.72},${-n.r * 0.72})`}>
              <circle className="flagdot" r={8} />
              <text dy="0.35em" textAnchor="middle">{n.flagged}</text>
            </g>
          )}
          {n.topic.rank?.[us] && (
            <g className={`ov-rank tier-${n.topic.rank[us].tier}`} transform={`translate(${-n.r * 0.72},${-n.r * 0.72})`}>
              <title>{`Rank ${n.topic.rank[us].position}: ${TIER_NAMES[n.topic.rank[us].tier]}`}</title>
              <circle r={11} />
              <text dy="0.35em" textAnchor="middle">{n.topic.rank[us].position}</text>
            </g>
          )}
          <text className="ov-topic-name" textAnchor="middle">
            {n.lines.map((line, i) => (
              <tspan key={i} x={0} y={-n.r - 10 - (n.lines.length - 1 - i) * 15}>{line}</tspan>
            ))}
          </text>
        </g>
      );
    }
    if (n.kind === "doc") {
      const w = n.w;
      return (
        <g className="ov-doc">
          <rect className="ov-doc-box" x={-w / 2} y={-n.h / 2} width={w} height={n.h} rx={6} />
          <path className="ov-doc-icon" d={`M${-w / 2 + 9},-6 h6 l3,3 v9 h-9 z`} />
          <text className="ov-doc-name">
            {n.lines.map((line, i) => (
              <tspan key={i} x={-w / 2 + 24} y={(i - (n.lines.length - 1) / 2) * 12} dy="0.35em">{line}</tspan>
            ))}
          </text>
        </g>
      );
    }
    return (
      <g className="ov-unit">
        <rect className={`ov-mini ${isReview(n.unit) ? "gU" : `g${n.group}`}`} x={-n.cw / 2} y={-n.ch / 2} width={n.cw} height={n.ch} rx={Math.min(2, n.cw / 5)} />
      </g>
    );
  }, [us]);

  const nodeLabel = useCallback((n) =>
    n.kind === "topic" ? `Topic: ${n.topic.name}, ${n.topic.units.length} statements`
      : n.kind === "doc" ? `Document: ${n.doc.name}`
        : `Statement: ${n.unit.text}`, []);

  const onNodeClick = useCallback((n, circle) => {
    if (n.kind === "topic") onOpenTopic(n.topic.id, null, circle || null);
    else if (n.kind === "doc") onOpenDocument(n.doc.id, null);
    else onOpenTopic(n.unit.topic, { unitId: n.unit.id, layer: model.homeLayer(n.unit) });
  }, [onOpenTopic, onOpenDocument, model]);

  const { parties } = model.data;
  return (
    <div className="ov-wrap" ref={wrapRef}>
      <ForceGraph
        nodes={nodes}
        links={links}
        configure={configure}
        renderNode={renderNode}
        linkClass={linkClass}
        linkPath={routeLink}
        linkWidth={linkWidth}
        related={related}
        onNodeClick={onNodeClick}
        nodeLabel={nodeLabel}
        ariaLabel="Documents, statements, and topics"
        onHover={setHover}
        bottomPad={50}
        zoomInto={zoomInto}
        highlight={highlight}
        onBackgroundClick={onBackgroundClick}
        enterFrom={enterFrom}
        Underlay={IssueAreas}
      />
      <div className="ov-legend legend">
        {[["A", model.actorName(parties.A)], ["B", model.actorName(parties.B)], ["I", GROUP_NAME.I.toLowerCase()],
          ["M", GROUP_NAME.M.toLowerCase()], ["U", "type or view unclear"]].map(([g, label]) => (
          <span key={g}>
            <svg width="14" height="10" aria-hidden="true"><rect className={`ov-mini g${g}`} x="1" y="1" width="12" height="8" rx="2" /></svg>
            {" "}{label}
          </span>
        ))}
        <span><svg width="12" height="12" aria-hidden="true"><circle className="flagdot" cx="6" cy="6" r="4" /></svg> attribution to check</span>
        <span><svg width="12" height="12" aria-hidden="true"><circle className="ov-topic-circle no-party" cx="6" cy="6" r="5" /></svg> no party statements</span>
        {model.data.topics.some((t) => t.issue != null) && (
          <span><svg width="14" height="14" aria-hidden="true"><g className="ov-issue"><circle cx="7" cy="7" r="6" /></g></svg> topics with similar statements</span>
        )}
      </div>
      <OverviewPanels model={model} open={panel} setOpen={setPanel} actor={actor} onActor={onActor} onProfile={onProfile} staleRejections={staleRejections}
        onOpenDocument={onOpenDocument} />
      {actor && (
        <div className="ov-actor">
          <Glyph side={model.actorList.find((a) => a.id === actor)?.group} /> {model.actorName(actor)}
          <span className="muted"> · {[...actorSet].filter((id) => id[0] === "u").length} statements in{" "}
            {[...actorSet].filter((id) => id[0] === "t").length} topics</span>
          <button type="button" className="ghost small" onClick={() => onProfile(actor)}>Profile</button>
          <button type="button" className="ghost small" aria-label="Clear actor" onClick={() => onActor(actor)}>×</button>
        </div>
      )}
      {hover && <Preview model={model} node={hover.node} at={hover} />}
    </div>
  );
}

export default memo(CaseOverview);

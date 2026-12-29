import { useEffect, useMemo, useRef } from "react";
import { forceCollide, forceSimulation, forceX, forceY } from "d3-force";
import { select } from "d3-selection";

const W = 640;
const H = 440;
const CAP = 500;

function bubbleLayout(topics, total, nDots) {
  const nodes = topics.map((t, i) => ({ ...t, i, r: 3.6 * Math.sqrt((t.n / total) * nDots * 1.4) + 9,
    x: W / 2 + Math.cos(i * 2.4) * 40 * Math.sqrt(i), y: H / 2 + Math.sin(i * 2.4) * 40 * Math.sqrt(i) }));
  const sim = forceSimulation(nodes).stop()
    .force("x", forceX(W / 2).strength(0.05)).force("y", forceY(H / 2).strength(0.07))
    .force("c", forceCollide((d) => d.r + 6).iterations(3));
  for (let k = 0; k < 300; k += 1) sim.tick();
  for (const n of nodes) {
    n.x = Math.max(n.r + 4, Math.min(W - n.r - 4, n.x));
    n.y = Math.max(n.r + 14, Math.min(H - n.r - 4, n.y));
  }
  return nodes;
}

/** The graph as it takes shape during a run, from what the run has reported so far. */
export default function BuildView({ status }) {
  const svgRef = useRef(null);
  const sim = useRef(null);
  const dots = useRef([]);

  const c = status.counts || {};
  const steps = status.steps || {};
  const topicsKey = JSON.stringify(status.topics || []);
  const topics = useMemo(() => JSON.parse(topicsKey), [topicsKey]);
  let count = 0;
  if (c.statements != null) count = c.statements;
  else if (status.step === "extract") count = steps.extract?.done || 0;
  else if (c.paragraphs != null) count = 0;
  const shown = Math.min(CAP, count);
  const sortedShare = status.state === "done" || ["topics", "candidates", "relations"].includes(status.step) ? 1
    : status.step === "classify" && steps.classify?.total ? steps.classify.done / steps.classify.total : 0;
  const phase = topics.length ? "topics" : c.statements != null ? "statements" : "paragraphs";

  useEffect(() => {
    const s = forceSimulation([]).alphaDecay(0.01).velocityDecay(0.3)
      .force("x", forceX(W / 2).strength(0.012)).force("y", forceY(H / 2).strength(0.018))
      .force("c", forceCollide(3.4));
    sim.current = s;
    const svg = select(svgRef.current);
    s.on("tick", () => {
      svg.select("g.dots").selectAll("circle").data(dots.current).join("circle")
        .attr("r", 2.6).attr("cx", (d) => d.x).attr("cy", (d) => d.y)
        .attr("class", (d) => (d.sorted ? "bd sorted" : "bd"));
    });
    return () => s.stop();
  }, []);

  useEffect(() => {
    const s = sim.current;
    if (!s) return;
    let list = dots.current;
    if (list.length > shown) list = list.slice(0, shown);
    while (list.length < shown) {
      const a = Math.random() * Math.PI * 2;
      const r = 20 + Math.random() * 60;
      list.push({ x: W / 2 + Math.cos(a) * r, y: H / 2 + Math.sin(a) * r });
    }
    const nSorted = Math.round(sortedShare * list.length);
    list.forEach((d, i) => { d.sorted = i < nSorted; });
    dots.current = list;
    s.nodes(list);
    s.alpha(Math.max(s.alpha(), 0.3)).restart();
  }, [shown, sortedShare]);

  useEffect(() => {
    const s = sim.current;
    if (!s || !topics.length) return;
    const total = topics.reduce((n, t) => n + t.n, 0);
    const layout = bubbleLayout([...topics].sort((a, b) => b.n - a.n), total, dots.current.length);
    const list = dots.current;
    let k = 0;
    for (const t of layout) {
      const share = Math.round((t.n / total) * list.length);
      for (let j = 0; j < share && k < list.length; j += 1, k += 1) list[k].topic = t;
    }
    for (; k < list.length; k += 1) list[k].topic = layout[layout.length - 1];
    s.force("x", forceX((d) => d.topic?.x ?? W / 2).strength(0.06))
      .force("y", forceY((d) => d.topic?.y ?? H / 2).strength(0.06));
    s.alpha(0.8).restart();
    const g = select(svgRef.current).select("g.bubbles");
    const b = g.selectAll("g.bb").data(layout, (d) => d.name).join((enter) => {
      const e = enter.append("g").attr("class", "bb");
      e.append("circle");
      e.append("text");
      return e;
    });
    b.attr("transform", (d) => `translate(${d.x},${d.y})`);
    b.select("circle").attr("r", (d) => d.r);
    b.select("text").attr("y", (d) => -d.r - 4).text((d) => (d.r > 22 ? (d.name.length > 30 ? `${d.name.slice(0, 29)}…` : d.name) : ""));
  }, [topics]);

  const caption = {
    paragraphs: status.step === "extract" ? `${steps.extract?.done || 0} of ${steps.extract?.total || "?"} paragraphs read` : "Reading the documents…",
    statements: status.step === "classify" ? `${c.statements} statements, ${Math.round(sortedShare * 100)}% sorted into layers` : `${c.statements} statements found`,
    topics: `${c.statements} statements in ${topics.length} topics${c.relations != null ? `, ${c.relations} relations between the parties` : status.step === "relations" ? ", labeling relations…" : ""}`,
  }[phase];

  return (
    <figure className={`build-view ${status.state === "running" ? "running" : ""} ${status.step === "relations" ? "linking" : ""}`}>
      <svg ref={svgRef} viewBox={`0 0 ${W} ${H}`} role="img" aria-label="The topic graph as it is built">
        <g className="bubbles" />
        <g className="dots" />
      </svg>
      <figcaption className="muted small">{caption}{count > CAP ? ` (${CAP} shown)` : ""}</figcaption>
    </figure>
  );
}

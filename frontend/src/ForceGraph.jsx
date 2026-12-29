import { memo, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { forceLink, forceSimulation } from "d3-force";
import { interpolateZoom } from "d3-interpolate";
import { select } from "d3-selection";
import { zoom, zoomIdentity } from "d3-zoom";

const endId = (end) => (typeof end === "object" ? end.id : end);
const linkKey = (l) => `${endId(l.source)}>${endId(l.target)}`;
const layoutCache = new Map();
const seedCache = new Map();
const MAX_TICKS = 400;
const GOLDEN_ANGLE = 2.39996;
const POSITION_KEYS = { x: 1, y: 1, vx: 1, vy: 1, fx: 1, fy: 1, index: 1 };

/** A zoomable force-directed SVG graph with a precomputed layout. */
function ForceGraph({
  nodes,
  links,
  configure,
  renderNode,
  linkClass,
  linkPath,
  linkWidth,
  Overlay,
  TopOverlay,
  overlayProps,
  related,
  focusId,
  onNodeClick,
  nodeLabel,
  ariaLabel,
  onHover,
  bottomPad = 0,
  minFitScale = 0.15,
  onBackgroundClick,
  zoomInto,
  enterFrom,
  outlineOf,
  onZoomOut,
  Underlay,
  highlight,
  dim = true,
  seedKey,
  lodScale,
}) {
  const svgRef = useRef(null);
  const viewRef = useRef(null);
  const zoomRef = useRef(null);
  const lodRef = useRef(lodScale);
  lodRef.current = lodScale;
  const onZoomOutRef = useRef(onZoomOut);
  onZoomOutRef.current = onZoomOut;
  const enterRef = useRef(null);
  const exitRef = useRef(null);
  const transformRef = useRef(zoomIdentity);
  const nodeEls = useRef(new Map());
  const linkEls = useRef(new Map());
  const hoverRef = useRef(null);
  const drag = useRef(null);
  const listeners = useRef(new Set());
  const userZoomed = useRef(false);
  const wholeGraphScale = useRef(0);
  const animating = useRef(false);
  const exited = useRef(false);

  const structureKey = nodes.map((n) => n.id).join("|") + "#" + links.map(linkKey).join("|");

  const { sim, simNodes, simLinks, nodeById } = useMemo(() => {
    const cached = layoutCache.get(structureKey);
    const simNodes = nodes.map((n) => ({ ...n, ...(cached?.get(n.id) || {}) }));
    const simLinks = links.map((l) => ({ ...l }));
    const prev = !cached && seedKey ? seedCache.get(seedKey) : null;
    let seeded = 0;
    if (prev) {
      simNodes.forEach((n, i) => {
        if (n.fx != null) return;
        const p = prev.get(n.id);
        const l = p ? null : links.find((x) => x.source === n.id && prev.has(x.target));
        const at = p || (l && prev.get(l.target));
        if (!at) return;
        const a = i * GOLDEN_ANGLE;
        [n.x, n.y] = p ? [p.x, p.y] : [at.x + 60 * Math.cos(a), at.y + 60 * Math.sin(a)];
        if (p) seeded += 1;
      });
    }
    const sim = forceSimulation(simNodes).force("link", forceLink(simLinks).id((d) => d.id)).stop();
    configure(sim, simNodes, simLinks);
    if (!cached) {
      if (prev && seeded >= simNodes.length / 2) sim.alpha(0.3);
      const ticks = Math.min(MAX_TICKS, Math.ceil(Math.log(sim.alphaMin() / sim.alpha()) / Math.log(1 - sim.alphaDecay())));
      sim.tick(ticks);
      sim.finish?.();
      layoutCache.set(structureKey, new Map(simNodes.map((n) => [n.id, { x: n.x, y: n.y }])));
    }
    if (seedKey) seedCache.set(seedKey, new Map([...(seedCache.get(seedKey) || []), ...simNodes.map((n) => [n.id, { x: n.x, y: n.y }])]));
    sim.alpha(0);
    return { sim, simNodes, simLinks, nodeById: new Map(simNodes.map((n) => [n.id, n])) };
  }, [structureKey]);
  for (const n of nodes) {
    const s = nodeById.get(n.id);
    if (!s || s === n) continue;
    for (const k in n) if (!(k in POSITION_KEYS)) s[k] = n[k];
  }

  const applyPositions = () => {
    for (const n of simNodes) {
      const el = nodeEls.current.get(n.id);
      if (el) el.setAttribute("transform", `translate(${n.x},${n.y})`);
    }
    for (const l of simLinks) {
      const el = linkEls.current.get(linkKey(l));
      if (!el) continue;
      el.setAttribute("d", linkPath ? linkPath(l, simNodes) : `M${l.source.x},${l.source.y}L${l.target.x},${l.target.y}`);
    }
    for (const fn of listeners.current) fn();
  };

  const applyHighlight = () => {
    const active = hoverRef.current ?? (!highlight && focusId && nodeById.has(focusId) ? focusId : null);
    const set = active ? related(active) : highlight || null;
    const state = (id) => (!set ? "" : id === active ? "hl-active" : set.has(id) ? "hl-near" : dim ? "hl-dim" : "");
    for (const [id, el] of nodeEls.current) {
      el.classList.remove("hl-active", "hl-near", "hl-dim");
      const s = state(id);
      if (s) el.classList.add(s);
    }
    for (const l of simLinks) {
      const el = linkEls.current.get(linkKey(l));
      if (!el) continue;
      el.classList.remove("hl-near", "hl-dim");
      if (set) {
        const on = (id) => id === active || set.has(id);
        if (on(l.source.id) && on(l.target.id)) el.classList.add("hl-near");
        else if (dim) el.classList.add("hl-dim");
      }
    }
  };

  const fit = (focus = false) => {
    const svg = svgRef.current;
    if (!svg || !zoomRef.current || simNodes.length === 0) return;
    const { width, height } = svg.getBoundingClientRect();
    if (!width || !height) return;
    const t = fitTransform(focus);
    if (t) select(svg).call(zoomRef.current.transform, t);
  };
  const fitTransform = (focus) => {
    const svg = svgRef.current;
    const { width, height } = svg.getBoundingClientRect();
    if (!width || !height) return null;
    wholeGraphScale.current = bounds(simNodes, width, height).k;
    return bounds(simNodes, width, height, focus).t;
  };
  const bounds = (shown, width, height, readable = false) => {
    let x0 = -30, y0 = -40, x1 = 30, y1 = 20 + bottomPad;
    for (const n of shown) {
      const hw = n.w ? n.w / 2 + 12 : (n.r || 5) + (n.kind === "doc" ? 70 : 16);
      const hh = n.h ? n.h / 2 + 12 : hw;
      x0 = Math.min(x0, n.x - hw); y0 = Math.min(y0, n.y - hh - (n.kind === "topic" ? 24 : 0));
      x1 = Math.max(x1, n.x + hw); y1 = Math.max(y1, n.y + hh + bottomPad);
    }
    const minK = readable ? minFitScale * Math.min(1, Math.max(0.6, width / 1200)) : 0.15;
    const k = Math.max(minK, Math.min(2, 0.94 * Math.min(width / (x1 - x0), height / (y1 - y0))));
    return { k, t: zoomIdentity.translate(width / 2 - (k * (x0 + x1)) / 2, height / 2 - (k * (y0 + y1)) / 2).scale(k) };
  };

  const animateTo = (to, ms, done) => {
    const svg = svgRef.current;
    const { width, height } = svg.getBoundingClientRect();
    if (!width || !height) {
      done?.();
      return;
    }
    const a = transformRef.current;
    const view = (t) => [(width / 2 - t.x) / t.k, (height / 2 - t.y) / t.k, width / t.k];
    const interp = interpolateZoom(view(a), view(to));
    const t0 = performance.now();
    animating.current = true;
    const step = (now) => {
      if (!svg.isConnected) {
        animating.current = false;
        return;
      }
      const s = Math.min(1, (now - t0) / ms);
      const e = s < 0.5 ? 2 * s * s : 1 - (-2 * s + 2) ** 2 / 2;
      const [cx, cy, w] = interp(e);
      const k = width / w;
      select(svg).call(zoomRef.current.transform, zoomIdentity.translate(width / 2 - cx * k, height / 2 - cy * k).scale(k));
      if (s < 1) requestAnimationFrame(step);
      else {
        animating.current = false;
        done?.();
      }
    };
    requestAnimationFrame(step);
  };
  const nodeTransform = (n) => {
    const { width, height } = svgRef.current.getBoundingClientRect();
    const k = Math.min(width, height) / (2.3 * (n.r || 40));
    return zoomIdentity.translate(width / 2 - n.x * k, height / 2 - n.y * k).scale(k);
  };

  useLayoutEffect(() => {
    const svg = svgRef.current;
    const z = zoom()
      .scaleExtent([0.05, 6])
      .filter((ev) => ev.type === "wheel" || (!ev.button && !(ev.target.closest && ev.target.closest(".fg-node"))))
      .on("zoom", (ev) => {
        if (ev.sourceEvent) userZoomed.current = true;
        if (onZoomOutRef.current && !animating.current && !exited.current && userZoomed.current) {
          const leave = exitRef.current?.(ev.transform);
          if (leave) {
            exited.current = true;
            onZoomOutRef.current(leave.circle);
          }
        }
        if (ev.sourceEvent && !animating.current && !exited.current) enterRef.current?.(ev.transform, ev.sourceEvent);
        transformRef.current = ev.transform;
        viewRef.current?.setAttribute("transform", ev.transform.toString());
        const lod = lodRef.current;
        if (lod) {
          const [a, b] = Array.isArray(lod) ? lod : [lod, Infinity];
          const k = ev.transform.k;
          svgRef.current.dataset.lod = k < a ? "far" : k < b ? "mid" : "near";
        }
      });
    zoomRef.current = z;
    select(svg).call(z).on("dblclick.zoom", null);
    return () => select(svg).on(".zoom", null);
  }, []);

  useLayoutEffect(() => {
    applyPositions();
    userZoomed.current = false;
    exited.current = false;
    const rect = svgRef.current.getBoundingClientRect();
    const node = enterFrom?.id && nodeById.get(enterFrom.id);
    const from = enterFrom && (node ? { x: node.x, y: node.y, r: node.r } : outlineOf?.(simNodes));
    if (from && rect.width) {
      const c = enterFrom.circle;
      const start = c
        ? (() => {
          const k = c.r / from.r;
          return zoomIdentity.translate(c.cx - rect.left - from.x * k, c.cy - rect.top - from.y * k).scale(k);
        })()
        : nodeTransform(from);
      select(svgRef.current).call(zoomRef.current.transform, start);
      const to = fitTransform(true);
      if (to) animateTo(to, 450);
    } else fit(true);
    applyHighlight();
    sim.on("tick", applyPositions);
    sim.on("end", () => {
      sim.finish?.();
      applyPositions();
    });
    sim.on("end.cache", () => layoutCache.set(structureKey, new Map(simNodes.map((n) => [n.id, { x: n.x, y: n.y }]))));
    return () => sim.stop();
  }, [sim]);

  useEffect(() => {
    const svg = svgRef.current;
    if (typeof ResizeObserver === "undefined") return undefined;
    const ro = new ResizeObserver(() => !userZoomed.current && fit(true));
    ro.observe(svg);
    return () => ro.disconnect();
  }, [sim]);

  useEffect(applyHighlight);

  useEffect(() => {
    const n = focusId && nodeById.get(focusId);
    const svg = svgRef.current;
    if (!n || !svg || !zoomRef.current || animating.current) return;
    const { width, height } = svg.getBoundingClientRect();
    const t = transformRef.current;
    const hw = ((n.w || 2 * (n.r || 10)) / 2) * t.k, hh = ((n.h || 2 * (n.r || 10)) / 2) * t.k;
    const sx = t.x + n.x * t.k, sy = t.y + n.y * t.k;
    if (sx - hw >= 0 && sx + hw <= width && sy - hh >= 0 && sy + hh <= height - bottomPad) return;
    animateTo(zoomIdentity.translate(width / 2 - n.x * t.k, height / 2 - n.y * t.k).scale(t.k), 300);
  }, [focusId, nodeById]);

  const toGraph = (ev) => {
    const rect = svgRef.current.getBoundingClientRect();
    const t = transformRef.current;
    return [(ev.clientX - rect.left - t.x) / t.k, (ev.clientY - rect.top - t.y) / t.k];
  };
  const onPointerDown = (ev, n) => {
    if (ev.button !== 0) return;
    ev.stopPropagation();
    if (n.drag === false) {
      drag.current = { node: n, startX: ev.clientX, startY: ev.clientY, moved: false, fixedNode: true };
      return;
    }
    ev.currentTarget.setPointerCapture?.(ev.pointerId);
    drag.current = { node: n, startX: ev.clientX, startY: ev.clientY, moved: false, pinned: n.fx != null };
  };
  const onPointerMove = (ev) => {
    const d = drag.current;
    if (!d || d.background) return;
    if (!d.moved && Math.hypot(ev.clientX - d.startX, ev.clientY - d.startY) < 4) return;
    if (d.fixedNode) {
      d.moved = true;
      return;
    }
    d.moved = true;
    const [x, y] = toGraph(ev);
    d.node.fx = x;
    d.node.fy = y;
    sim.alphaTarget(0.2).restart();
  };
  const onPointerUp = (ev) => {
    const d = drag.current;
    drag.current = null;
    if (!d) return;
    if (d.background) {
      if (Math.hypot(ev.clientX - d.startX, ev.clientY - d.startY) < 4) onBackgroundClick?.();
      return;
    }
    if (d.fixedNode) {
      if (!d.moved) click(d.node);
      return;
    }
    sim.alphaTarget(0);
    if (!d.moved) {
      click(d.node);
      return;
    }
    if (!d.pinned) {
      d.node.fx = null;
      d.node.fy = null;
    }
  };
  enterRef.current = (t, ev) => {
    if (!zoomInto) return;
    const rect = svgRef.current.getBoundingClientRect();
    const px = ev?.clientX != null ? ev.clientX - rect.left : rect.width / 2;
    const py = ev?.clientY != null ? ev.clientY - rect.top : rect.height / 2;
    const gx = (px - t.x) / t.k, gy = (py - t.y) / t.k;
    for (const n of simNodes) {
      if (!zoomInto(n) || 2 * n.r * t.k < 0.5 * Math.min(rect.width, rect.height)) continue;
      if (Math.hypot(n.x - gx, n.y - gy) > n.r) continue;
      exited.current = true;
      animateTo(nodeTransform(n), 300, () => onNodeClick?.(n, screenCircle(n)));
      return;
    }
  };
  exitRef.current = (t) => {
    const { width, height } = svgRef.current.getBoundingClientRect();
    if (outlineOf) {
      const o = outlineOf(simNodes);
      return 2 * o.r * t.k < 0.6 * Math.min(width, height) ? { circle: screenCircle(o, t) } : null;
    }
    return wholeGraphScale.current && t.k < wholeGraphScale.current * 0.6 ? { circle: null } : null;
  };
  const screenCircle = (c, t = transformRef.current) => {
    const rect = svgRef.current.getBoundingClientRect();
    return { cx: rect.left + t.x + c.x * t.k, cy: rect.top + t.y + c.y * t.k, r: c.r * t.k };
  };
  const click = (n) => {
    if (zoomInto?.(n) && !animating.current) {
      const node = nodeById.get(n.id) || n;
      animateTo(nodeTransform(node), 380, () => onNodeClick?.(n, screenCircle(node)));
    } else onNodeClick?.(n);
  };
  const setHover = (id) => {
    if (hoverRef.current === id) return;
    hoverRef.current = id;
    applyHighlight();
    onHover?.(id ? nodeById.get(id) : null, id ? nodeEls.current.get(id)?.getBoundingClientRect() || null : null);
  };
  const subscribe = useMemo(() => (fn) => {
    listeners.current.add(fn);
    return () => listeners.current.delete(fn);
  }, []);

  return (
    <div className="fg">
      <svg
        ref={svgRef}
        className="fg-svg"
        role="group"
        aria-label={ariaLabel}
        onPointerDown={(ev) => {
          if (ev.button === 0 && !ev.target.closest?.(".fg-node")) {
            drag.current = { background: true, startX: ev.clientX, startY: ev.clientY };
          }
        }}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerLeave={() => setHover(null)}
      >
        <g ref={viewRef}>
          {Underlay && <OverlayHost Overlay={Underlay} props={overlayProps} nodeById={nodeById} subscribe={subscribe} />}
          <g className="fg-links">
            {simLinks.map((l) => {
              const cls = linkClass(l);
              if (!cls) return null;
              const k = linkKey(l);
              return (
                <path
                  key={k}
                  className={cls}
                  fill="none"
                  style={linkWidth ? { strokeWidth: linkWidth(l) } : undefined}
                  ref={(el) => (el ? linkEls.current.set(k, el) : linkEls.current.delete(k))}
                />
              );
            })}
          </g>
          {Overlay && <OverlayHost Overlay={Overlay} props={overlayProps} nodeById={nodeById} subscribe={subscribe} />}
          <g className="fg-nodes">
            {simNodes.map((n) => {
              const label = nodeLabel ? nodeLabel(n) : null;
              const interactive = label != null;
              return (
                <g
                  key={n.id}
                  ref={(el) => (el ? nodeEls.current.set(n.id, el) : nodeEls.current.delete(n.id))}
                  className={`fg-node ${interactive ? "clickable" : ""}`}
                  role={interactive ? "button" : undefined}
                  tabIndex={interactive ? 0 : undefined}
                  aria-label={label || undefined}
                  onPointerDown={(ev) => onPointerDown(ev, n)}
                  onPointerEnter={() => setHover(n.id)}
                  onPointerLeave={() => hoverRef.current === n.id && setHover(null)}
                  onFocus={() => setHover(n.id)}
                  onBlur={() => hoverRef.current === n.id && setHover(null)}
                  onKeyDown={(ev) => {
                    if (interactive && (ev.key === "Enter" || ev.key === " ")) {
                      ev.preventDefault();
                      onNodeClick?.(n);
                    }
                  }}
                  onClick={(ev) => {
                    if (ev.detail === 0 || !ev.isTrusted) onNodeClick?.(n);
                  }}
                >
                  {renderNode(n)}
                </g>
              );
            })}
          </g>
          {TopOverlay && <OverlayHost Overlay={TopOverlay} props={overlayProps} nodeById={nodeById} subscribe={subscribe} />}
        </g>
      </svg>
      <div className="fg-controls">
        <button type="button" aria-label="Zoom in" onClick={() => { userZoomed.current = true; select(svgRef.current).call(zoomRef.current.scaleBy, 1.3); }}>+</button>
        <button type="button" aria-label="Zoom out" onClick={() => { userZoomed.current = true; select(svgRef.current).call(zoomRef.current.scaleBy, 1 / 1.3); }}>−</button>
        <button type="button" onClick={() => { userZoomed.current = false; fit(); }}>Fit</button>
      </div>
    </div>
  );
}

function OverlayHost({ Overlay, props, nodeById, subscribe }) {
  const [, setVersion] = useState(0);
  useEffect(() => subscribe(() => setVersion((v) => v + 1)), [subscribe]);
  return <Overlay {...props} nodeById={nodeById} />;
}

export default memo(ForceGraph);

/** Separates rectangles after the layout has settled so no two overlap, alternating with pushes along the other axis so a card stuck against a fixed hub gets around it. */
export function separateRects(nodes, pad = 10, rounds = 120) {
  const short = rectCollide(nodes, pad, 1);
  const long = rectCollide(nodes, pad, 1, true);
  for (let i = 0; i < rounds; i++) (i >= 20 && i % 3 === 2 ? long : short)();
}

/** A force that pushes overlapping rectangles (nodes with w and h) apart along the axis of smaller overlap, where a fixed node (fx set) stays and the other node takes the whole push. */
export function rectCollide(nodes, pad = 10, strength = 0.7, otherAxis = false) {
  return () => {
    for (let i = 0; i < nodes.length; i++) {
      const a = nodes[i];
      for (let j = i + 1; j < nodes.length; j++) {
        const b = nodes[j];
        const dx = b.x - a.x, dy = b.y - a.y;
        const ox = (a.w + b.w) / 2 + pad - Math.abs(dx);
        const oy = (a.h + b.h) / 2 + pad - Math.abs(dy);
        if (ox <= 0 || oy <= 0) continue;
        const aFixed = a.fx != null, bFixed = b.fx != null;
        if (aFixed && bFixed) continue;
        const shareA = aFixed ? 0 : bFixed ? 1 : 0.5;
        const shareB = 1 - shareA;
        if ((ox < oy) !== otherAxis) {
          const m = Math.sign(dx || 1) * ox * strength;
          a.x -= m * shareA;
          b.x += m * shareB;
        } else {
          const m = Math.sign(dy || 1) * oy * strength;
          a.y -= m * shareA;
          b.y += m * shareB;
        }
      }
    }
  };
}

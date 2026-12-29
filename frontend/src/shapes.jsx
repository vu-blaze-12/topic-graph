/** The SVG shape of a group, so groups never differ by color alone: A a circle, B a square, an involved actor a filled diamond, media a hollow triangle. */
export function Shape({ side, x = 0, y = 0, r = 7, className = "" }) {
  if (side === "A") return <circle className={`shape sA ${className}`} cx={x} cy={y} r={r} />;
  if (side === "B") {
    const s = r * 0.9;
    return <rect className={`shape sB ${className}`} x={x - s} y={y - s} width={s * 2} height={s * 2} />;
  }
  if (side === "M") {
    return <polygon className={`shape sM ${className}`} points={`${x},${y - r} ${x + r},${y + r * 0.8} ${x - r},${y + r * 0.8}`} />;
  }
  return (
    <polygon
      className={`shape ${side === "I" ? "sI" : "sS"} ${className}`}
      points={`${x},${y - r} ${x + r},${y} ${x},${y + r} ${x - r},${y}`}
    />
  );
}

/** A group shape as a small inline icon. */
export function Glyph({ side, size = 14 }) {
  const c = size / 2;
  return (
    <svg className="glyph" width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden="true">
      <Shape side={side} x={c} y={c} r={c - 2} />
    </svg>
  );
}


const WHAT_IS_MISSING = {
  split_fallback_pysbd: "split by pysbd instead of the LLM",
  extraction_failed: "no statements extracted",
  classify_failed: "no type, speaker or party",
  describe_failed: "no subject, so paired by wording alone",
  pair_labels_failed: "pairs labeled unclear",
  propose_pairs_failed: "no pairs proposed from the whole case",
  review_failed: "not reviewed for the background",
  evidence_links_failed: "evidence not linked to party statements",
};

/** Show the model calls that failed in the run and what their items lack. */
export default function FailedCalls({ problems }) {
  if (!problems?.length) return null;
  const groups = new Map();
  for (const p of problems) {
    const key = `${p.step}:${p.problem}`;
    const g = groups.get(key) || { step: p.step, problem: p.problem, calls: 0, items: [] };
    g.calls += 1;
    g.items.push(...p.items);
    groups.set(key, g);
  }
  return (
    <details className="choice failed-calls">
      <summary>{problems.length} model {problems.length === 1 ? "call" : "calls"} failed in this run</summary>
      <table className="choice-table">
        <thead>
          <tr><th>Step</th><th>Calls</th><th>Items</th><th>Effect</th></tr>
        </thead>
        <tbody>
          {[...groups.values()].map((g) => (
            <tr key={`${g.step}:${g.problem}`}>
              <td>{g.step}</td>
              <td>{g.calls}</td>
              <td title={g.items.join(", ")}>{g.items.length}</td>
              <td>{WHAT_IS_MISSING[g.problem] || g.problem}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}

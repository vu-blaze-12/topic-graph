const METHOD_NAMES = { agglomerative: "Ward", kmeans: "k-means", hdbscan: "HDBSCAN", louvain: "Louvain" };

/** Return one clustering setting in words, for example "Louvain, resolution 1.25". */
export function settingText(s) {
  if (s.method === "kmeans") return `k-means, k = ${s.k}${s.max_distance == null ? "" : `, max distance ${s.max_distance}`}`;
  if (s.method === "hdbscan") return `HDBSCAN, min size ${s.min_size}`;
  if (s.method === "louvain") return `Louvain, resolution ${s.resolution}`;
  return `Ward, distance ${s.distance}`;
}

const sameSetting = (a, b) => !!a && !!b && JSON.stringify(a) === JSON.stringify(b);
const pct = (x) => `${Math.round(x * 100)}%`;
const statements = (n) => `${n} ${n === 1 ? "statement" : "statements"}`;

function countBy(items, key) {
  const out = new Map();
  for (const x of items) out.set(key(x), (out.get(key(x)) || 0) + 1);
  return out;
}

function MethodTable({ settings, chosen }) {
  const methods = Object.keys(METHOD_NAMES).filter((m) => settings.some((r) => r.setting.method === m));
  return (
    <table className="choice-table">
      <thead>
        <tr><th>Method</th><th>Tried</th><th>Usable</th><th>Best usable setting</th><th>Topics</th><th>Links kept</th><th>Topics with a disagreement</th></tr>
      </thead>
      <tbody>
        {methods.map((m) => {
          const rows = settings.filter((r) => r.setting.method === m);
          const ok = rows.filter((r) => r.usable);
          const best = ok.reduce((a, r) => (!a || r.coverage > a.coverage || (r.coverage === a.coverage && r.contested_topics > a.contested_topics) ? r : a), null);
          const isChosen = m === chosen.setting.method;
          return (
            <tr key={m} className={isChosen ? "choice-chosen" : ""}>
              <td>{METHOD_NAMES[m]}{isChosen ? " (chosen)" : ""}</td>
              <td>{rows.length}</td>
              <td>{ok.length}</td>
              <td>{best ? settingText(best.setting) : "none"}</td>
              <td>{best ? best.topics : "-"}</td>
              <td>{best ? pct(best.coverage) : "-"}</td>
              <td>{best ? best.contested_topics : "-"}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function UsableTable({ settings, chosen, alternative, cutoff }) {
  const ok = settings.filter((r) => r.usable).sort((a, b) => b.coverage - a.coverage || b.contested_topics - a.contested_topics);
  return (
    <table className="choice-table">
      <thead>
        <tr><th>Setting</th><th>Topics</th><th>Largest</th><th>No topic</th><th>Links kept</th><th>Topics with a disagreement</th><th></th></tr>
      </thead>
      <tbody>
        {ok.map((r) => {
          const isChosen = sameSetting(r.setting, chosen.setting);
          const isAlt = !isChosen && sameSetting(r.setting, alternative?.setting);
          return (
            <tr key={JSON.stringify(r.setting)} className={isChosen ? "choice-chosen" : r.coverage < cutoff ? "choice-out" : ""}>
              <td>{settingText(r.setting)}</td>
              <td>{r.topics}</td>
              <td>{r.largest}</td>
              <td>{r.no_topic}</td>
              <td>{pct(r.coverage)}</td>
              <td>{r.contested_topics}</td>
              <td className="small">{isChosen ? "chosen" : isAlt ? "the other rule's pick" : r.coverage < cutoff ? "below 80% of the best" : ""}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

/** Explains how the clustering setting behind the topics was picked from all tried settings. */
export default function TopicChoice({ selection }) {
  const { limits, settings = [], chosen, alternative, after_joining: after } = selection;
  if (!limits) {
    return <p className="muted small">This run has no record of the clustering limits. Rerun the issues step to see how the topics were chosen.</p>;
  }
  const usable = settings.filter((r) => r.usable);
  const best = Math.max(0, ...usable.map((r) => r.coverage));
  const cutoff = limits.contested_within * best;
  const covered = usable.filter((r) => r.coverage >= cutoff);
  const methods = countBy(settings, (r) => r.setting.method);
  const failures = countBy(settings.flatMap((r) => r.failed || []), (f) => f);
  const mostContested = limits.selection_rule === "most_contested";
  return (
    <details className="choice">
      <summary>
        How the topics were chosen: {settingText(chosen.setting)}, {after.topics} topics, {pct(after.coverage)} of the linked pairs in one topic
      </summary>
      <ol className="choice-steps">
        <li>
          <strong>{settings.length} settings tried</strong> on {selection.statements} party statements with {selection.confirmed_links} confirmed links:{" "}
          {[...methods].map(([m, n]) => `${METHOD_NAMES[m]} ${n}`).join(", ")}. Only Louvain sees the links.
        </li>
        <li>
          <strong>{usable.length} usable.</strong> A setting is usable with {limits.min_topics} to {limits.max_topics} topics, at least {limits.min_topic_size} statements
          per topic, at most {pct(limits.max_topic_share)} of the statements in one topic, and at most {pct(limits.max_no_topic_share)} in no topic.
          {failures.size > 0 && ` The others miss: ${[...failures].map(([f, n]) => `${f} (${n})`).join(", ")}.`}
        </li>
        {mostContested ? (
          <>
            <li>
              <strong>{covered.length} keep enough links together.</strong> The best usable setting keeps {pct(best)} of the linked pairs in one topic.
              A setting stays in the race if it keeps at least {pct(limits.contested_within)} of that, {pct(cutoff)}.
            </li>
            <li>
              <strong>Pick the one with the most topics that hold a disagreement:</strong> {settingText(chosen.setting)} with {chosen.contested_topics}.
              Ties go to more links kept, then more topics. Picking by links kept alone would give {alternative ? `${settingText(alternative.setting)} (${alternative.topics} topics, ${pct(alternative.coverage)})` : "the same setting"}.
            </li>
          </>
        ) : (
          <li>
            <strong>Pick the one that keeps the most linked pairs in one topic:</strong> {settingText(chosen.setting)}, {pct(chosen.coverage)}.
            Ties go to more topics with a disagreement.
          </li>
        )}
        <li>
          <strong>After the choice.</strong> {statements(after.moved)} linked into two or more other topics moved to their strongest link
          {limits.outlier_max_cos != null && `, and ${statements(selection.outliers)} without a link and below cosine ${limits.outlier_max_cos} to their topic went to no topic`}.
          Linked pairs in one topic: {pct(chosen.coverage)} before, {pct(after.coverage)} after.
        </li>
      </ol>
      <p className="muted small">The {settings.length} results are not averaged or combined. One setting is picked, and the topics come from that setting alone.</p>
      <h4>Best usable setting per method</h4>
      <MethodTable settings={settings} chosen={chosen} />
      <details>
        <summary>All {usable.length} usable settings</summary>
        <UsableTable settings={settings} chosen={chosen} alternative={alternative} cutoff={mostContested ? cutoff : -1} />
      </details>
    </details>
  );
}

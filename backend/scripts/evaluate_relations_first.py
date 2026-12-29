"""Evaluate the relations-first pipeline on finished runs, without any model call.

Usage: python scripts/evaluate_relations_first.py sim1 sim2 sim3 sim4 [--out results.md]

For each case it reads runs/<case>/case.json (with links) and reports:

1. Pairing recall: when all A-B pairs were labeled, the share of confirmed pairs (conflict,
   different preference, agreement) and of disagreements that the nearest-k search finds, per
   embedding space and k.
2. Clustering: for each embedding space and selection rule, the chosen setting, its topics,
   statements in no topic, links kept in one topic before and after joining, and topics with a
   disagreement.
3. Topics-first baseline: how many of the same links the old clustering of all statements keeps
   in one topic (Ward at distance 1.8, and k-means with k=20 and distance 0.9).
4. Ranking stability: overlap of the statements in tier 1 and 2 topics between the chosen
   setting and the next five usable settings.
5. Evidence: third-party statements attached at several similarity thresholds.
6. Outliers: how many party statements without a link fall below several cutoffs of the
   similarity to their topic's centroid, with the weakest examples.
7. Background review: when the run had `review_background` on, how the model's topic for each
   typed third-party statement compares with the similarity rule at several thresholds.
8. Evidence links: how many evidence statements support or contradict a party statement, and
   how often all labeling passes agree.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tg import issues, links, ranking, topics  # noqa: E402
from tg.pipeline import ROOT, load_config  # noqa: E402
from tg.schema import CONFIRMED_LABELS, DISAGREEMENT_LABELS, Link, Topic, Unit  # noqa: E402

SPACES = ["descriptor", "text", "both"]
RULES = ["most_links", "most_contested"]
KS = [1, 3, 5, 10]


def load(case_id: str) -> tuple:
    """Return the config, units, links, and run folder of a finished case."""
    cfg, _ = load_config(ROOT / "cases" / case_id)
    run_dir = ROOT / "runs" / case_id
    case = json.loads((run_dir / "case.json").read_text())
    units = [Unit.model_validate(u) for u in case["units"]]
    found = [Link.model_validate(x) for x in case.get("links", [])]
    return cfg, units, found, run_dir


def recall_table(cfg, units: list[Unit], found: list[Link], run_dir: Path) -> list[dict]:  # noqa: ANN001
    """Return the nearest-k recall per space and k, when all A-B pairs were labeled."""
    party = [u for u in units if links.is_party_statement(u)]
    a = [u for u in party if u.side == "A"]
    b = [u for u in party if u.side == "B"]
    if not found or len(found) != len(a) * len(b):
        return []
    label = {(x.a, x.b): x.label for x in found}
    rows = []
    for space in SPACES:
        v = links.statement_vectors(cfg, a + b, run_dir, embed_on=space)
        for k in KS:
            near = links.candidate_pairs(v[: len(a)], v[len(a) :], k, all_pairs_cap=0)
            got = [label[(a[i].id, b[j].id)] for i, j, _, _ in near]
            confirmed = sum(1 for x in found if x.label in CONFIRMED_LABELS)
            disagree = sum(1 for x in found if x.label in DISAGREEMENT_LABELS)
            rows.append(
                {
                    "space": space,
                    "k": k,
                    "pairs": len(near),
                    "confirmed_found": sum(1 for g in got if g in CONFIRMED_LABELS),
                    "confirmed_total": confirmed,
                    "disagreements_found": sum(1 for g in got if g in DISAGREEMENT_LABELS),
                    "disagreements_total": disagree,
                }
            )
    return rows


def relabel_nearest(
    found: list[Link], a: list[Unit], b: list[Unit], v: np.ndarray, k: int
) -> list[Link]:
    """Return the links with `nearest` recomputed in another space, for all-pairs cases."""
    near = {
        (a[i].id, b[j].id)
        for i, j, _, _ in links.candidate_pairs(v[: len(a)], v[len(a) :], k, all_pairs_cap=0)
    }
    return [x.model_copy(update={"nearest": (x.a, x.b) in near}) for x in found]


def priority_statements(
    topic_of: list[int], party: list[Unit], found: list[Link], side: str
) -> set[str]:
    """Return the IDs of party statements in tier 1 or 2 topics for `side`."""
    groups: dict[int, list[str]] = {}
    for u, t in zip(party, topic_of, strict=True):
        if t >= 0:
            groups.setdefault(t, []).append(u.id)
    by_id = {u.id: u.model_copy(update={"role": "party"}) for u in party}
    out: set[str] = set()
    for t, ids in groups.items():
        tier, _ = ranking.topic_tier(Topic(id=f"t{t}", name="", units=ids), by_id, found, side)
        if tier <= 2:
            out.update(ids)
    return out


def jaccard(x: set[str], y: set[str]) -> float:
    """Return the Jaccard overlap of two sets, 1 when both are empty."""
    return len(x & y) / len(x | y) if x | y else 1.0


def clustering_rows(cfg, units: list[Unit], found: list[Link], run_dir: Path) -> list[dict]:  # noqa: ANN001
    """Return the clustering figures per embedding space and selection rule."""
    party = [u for u in units if links.is_party_statement(u)]
    a = [u for u in party if u.side == "A"]
    b = [u for u in party if u.side == "B"]
    ordered = a + b
    index = {u.id: i for i, u in enumerate(ordered)}
    all_pairs = bool(found) and len(found) == len(a) * len(b)
    rows = []
    for space in SPACES:
        v = links.statement_vectors(cfg, ordered, run_dir, embed_on=space)
        space_links = relabel_nearest(found, a, b, v, cfg.issues.pair_k) if all_pairs else found
        pairs = issues.link_pairs(space_links, index)
        similarity = {}
        for x in space_links:
            similarity[(index[x.a], index[x.b])] = similarity[(index[x.b], index[x.a])] = (
                x.similarity
            )
        for rule in RULES:
            trial = cfg.model_copy(
                update={"issues": cfg.issues.model_copy(update={"selection_rule": rule})}
            )
            found_setting = issues.search(trial, v, pairs)
            joined, moved = issues.join_linked(
                found_setting["topic_of"], ordered, pairs, similarity, cfg.issues.min_topic_size
            )
            after = issues.measure(joined, pairs)
            chosen = found_setting["chosen"]
            usable = sorted(
                (r for r in found_setting["settings"] if r["usable"] and r != chosen),
                key=lambda r: (-r["coverage"], -r["contested_topics"]),
            )[:5]
            base = priority_statements(joined, ordered, space_links, "A")
            overlaps = []
            for r in usable:
                other = issues.groups_of(
                    issues.cluster_labels(r["setting"], v, pairs), cfg.issues.min_topic_size
                )
                other, _ = issues.join_linked(
                    other, ordered, pairs, similarity, cfg.issues.min_topic_size
                )
                overlaps.append(
                    jaccard(base, priority_statements(other, ordered, space_links, "A"))
                )
            rows.append(
                {
                    "space": space,
                    "rule": rule,
                    "setting": chosen["setting"],
                    "usable": chosen["usable"],
                    "topics": after["topics"],
                    "no_topic": after["no_topic"],
                    "links": len(pairs),
                    "kept_before": chosen["links_kept"],
                    "kept_after": after["links_kept"],
                    "contested": after["contested_topics"],
                    "moved": moved,
                    "stability": round(float(np.mean(overlaps)), 2) if overlaps else None,
                }
            )
    return rows


def order_rows(
    cfg, units: list[Unit], found: list[Link], run_dir: Path, orders: int = 10
) -> list[dict]:  # noqa: ANN001
    """Return, per method, how its best usable setting changes when the statements are shuffled.

    The first order is the pipeline's own. The others are random with a fixed seed.
    """
    party = [u for u in units if links.is_party_statement(u)]
    found_setting = issues.search(
        cfg,
        links.statement_vectors(cfg, party, run_dir),
        issues.link_pairs(found, {u.id: i for i, u in enumerate(party)}),
    )
    best: dict[str, dict] = {}
    for r in found_setting["settings"]:
        method = r["setting"]["method"]
        if r["usable"] and (method not in best or r["coverage"] > best[method]["coverage"]):
            best[method] = r
    rng = np.random.default_rng(0)
    shuffles = [list(range(len(party)))] + [
        list(rng.permutation(len(party))) for _ in range(orders - 1)
    ]
    rows = []
    for r in best.values():
        topics, kept = [], []
        for order in shuffles:
            shuffled = [party[i] for i in order]
            index = {u.id: i for i, u in enumerate(shuffled)}
            pairs = issues.link_pairs(found, index)
            v = links.statement_vectors(cfg, shuffled, run_dir)
            labels = issues.cluster_labels(r["setting"], v, pairs)
            m = issues.measure(issues.groups_of(labels, cfg.issues.min_topic_size), pairs)
            topics.append(m["topics"])
            kept.append(m["coverage"])
        rows.append(
            {
                "setting": r["setting"],
                "topics": (min(topics), max(topics)),
                "kept": (min(kept), max(kept)),
            }
        )
    return rows


def baseline_rows(cfg, units: list[Unit], found: list[Link], run_dir: Path) -> list[dict]:  # noqa: ANN001
    """Return how many confirmed nearest links the topics-first clustering keeps together."""
    typed = [u for u in units if u.type_status == "ok" and u.duplicate_of is None]
    index = {u.id: i for i, u in enumerate(typed)}
    pairs = issues.link_pairs(found, index)
    v = topics.embed_texts(cfg, [u.text for u in typed], run_dir)
    rows = []
    for name, setting in (
        ("Ward, distance 1.8 (old default)", {"method": "agglomerative", "distance": 1.8}),
        ("k-means, k=20, distance 0.9", {"method": "kmeans", "k": 20, "max_distance": 0.9}),
    ):
        topic_of = issues.groups_of(issues.cluster_labels(setting, v))
        m = issues.measure(topic_of, pairs)
        rows.append({"name": name, "statements": len(typed), **m, "links": len(pairs)})
    return rows


def evidence_rows(cfg, units: list[Unit], run_dir: Path) -> dict:  # noqa: ANN001
    """Return how many third-party statements attach as evidence at several thresholds."""
    case = json.loads((run_dir / "case.json").read_text())
    sims = case.get("selection", {}).get("evidence_similarity", [])
    return {f"{t:.1f}": sum(1 for s in sims if s >= t) for t in (0.3, 0.4, 0.5, 0.6, 0.7)} | {
        "typed_third_party": len(sims)
    }


THRESHOLDS = (0.3, 0.4, 0.5, 0.6, 0.7)
OUTLIER_CUTOFFS = (0.3, 0.4, 0.5)


def outlier_lines(units: list[Unit], run_dir: Path) -> list[str]:
    """Return the outlier counts per cutoff and the five weakest examples, as Markdown."""
    built = json.loads((run_dir / "steps" / "issues.json").read_text())
    fit = built.get("unlinked_fit")
    if fit is None:
        return ["Outliers: the run has no topic fit. Rerun the issues step.", ""]
    text = {u.id: u.text for u in units}
    counts = ", ".join(f"{c}: {sum(1 for f in fit if f['cos'] < c)}" for c in OUTLIER_CUTOFFS)
    lines = [
        f"Outliers: of {len(fit)} party statements without a link, below cutoff {counts}.",
        "",
    ]
    for f in sorted(fit, key=lambda f: f["cos"])[:5]:
        lines.append(f"- {f['cos']:.2f} {text[f['unit']][:120]}")
    return [*lines, ""]


def review_lines(run_dir: Path) -> list[str]:
    """Return the comparison of the similarity rule with the model's review, as Markdown."""
    built = json.loads((run_dir / "steps" / "issues.json").read_text())
    rows = [r for r in built.get("review", []) if r["model"] is not None]
    if not rows:
        return ["Background review: not run for this case.", ""]
    placed = sum(1 for r in rows if r["model"] != "none")
    lines = [
        f"Background review: the model placed {placed} of {len(rows)} typed third-party "
        "statements in a topic.",
        "",
        "| threshold | similar (evidence) | of these, model same topic | other topic | none "
        "| below threshold, model places | agreement on evidence or not |",
        "|---|---|---|---|---|---|---|",
    ]
    for t in THRESHOLDS:
        above = [r for r in rows if r["cos"] >= t]
        below = [r for r in rows if r["cos"] < t]
        same = sum(1 for r in above if r["model"] == r["nearest"])
        none = sum(1 for r in above if r["model"] == "none")
        placed_below = sum(1 for r in below if r["model"] != "none")
        agree = len(above) - none + len(below) - placed_below
        lines.append(
            f"| {t:.1f} | {len(above)} | {same} | {len(above) - same - none} | {none} | "
            f"{placed_below} | {pct(agree, len(rows))} |"
        )
    return [*lines, ""]


def evidence_link_lines(run_dir: Path) -> list[str]:
    """Return the evidence link counts and the agreement of the passes, as Markdown."""
    case = json.loads((run_dir / "case.json").read_text())
    found = case.get("evidence_links", [])
    evidence = sum(len(t["evidence"]) for t in case["topics"])
    if not found:
        return ["Evidence links: none in this run.", ""]
    labels = Counter(x["label"] for x in found)
    unanimous = sum(1 for x in found if len(set(x["votes"])) == 1)
    return [
        f"Evidence links: of {evidence} evidence statements, {labels['supports']} support and "
        f"{labels['contradicts']} contradict a party statement. All passes agree on "
        f"{unanimous} of {len(found)} kept links.",
        "",
    ]


def pct(x: int, n: int) -> str:
    """Return x of n as a percentage."""
    return f"{100 * x / n:.0f}%" if n else "-"


def setting_text(s: dict) -> str:
    """Return a setting in words."""
    if s["method"] == "kmeans":
        return f"k-means k={s['k']} d={s['max_distance']}"
    if s["method"] == "hdbscan":
        return f"HDBSCAN min {s['min_size']}"
    if s["method"] == "louvain":
        return f"Louvain r={s['resolution']}"
    return f"Ward d={s['distance']}"


def main(argv: list[str] | None = None) -> None:
    """Print the evaluation tables as Markdown and write them to `--out` if given."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="+")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    lines: list[str] = []
    for case_id in args.cases:
        cfg, units, found, run_dir = load(case_id)
        party = [u for u in units if links.is_party_statement(u)]
        sides = Counter(u.side for u in party)
        labels = Counter(x.label for x in found)
        lines += [
            f"## {case_id}: {cfg.title}",
            "",
            f"{len(units)} statements, {sides['A']} of party A, {sides['B']} of party B. "
            f"{len(found)} labeled pairs: "
            + ", ".join(f"{labels[k]} {k.replace('_', ' ')}" for k in links.LABELS)
            + ".",
            "",
        ]
        rec = recall_table(cfg, units, found, run_dir)
        if rec:
            lines += [
                "Pairing recall (all A-B pairs labeled):",
                "",
                "| space | k | pairs labeled | confirmed found | disagreements found |",
                "|---|---|---|---|---|",
            ]
            for r in rec:
                lines.append(
                    f"| {r['space']} | {r['k']} | {r['pairs']} | "
                    f"{r['confirmed_found']} of {r['confirmed_total']} "
                    f"({pct(r['confirmed_found'], r['confirmed_total'])}) | "
                    f"{r['disagreements_found']} of {r['disagreements_total']} "
                    f"({pct(r['disagreements_found'], r['disagreements_total'])}) |"
                )
            lines.append("")
        lines += [
            "Clustering of party statements:",
            "",
            "| space | rule | chosen setting | topics | no topic | links kept (clustering) "
            "| links kept (after joining) | contested topics | ranking stability |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for r in clustering_rows(cfg, units, found, run_dir):
            lines.append(
                f"| {r['space']} | {r['rule']} | {setting_text(r['setting'])}"
                f"{'' if r['usable'] else ' (no usable setting)'} | {r['topics']} | "
                f"{r['no_topic']} | {r['kept_before']} of {r['links']} "
                f"({pct(r['kept_before'], r['links'])}) | {r['kept_after']} "
                f"({pct(r['kept_after'], r['links'])}) | {r['contested']} | {r['stability']} |"
            )
        lines += [
            "",
            "Input order (best usable setting per method, 10 orders of the statements):",
            "",
            "| setting | topics | links kept |",
            "|---|---|---|",
        ]
        for r in order_rows(cfg, units, found, run_dir):
            lines.append(
                f"| {setting_text(r['setting'])} | {r['topics'][0]} to {r['topics'][1]} | "
                f"{r['kept'][0]:.0%} to {r['kept'][1]:.0%} |"
            )
        lines += [
            "",
            "Topics-first baseline (all statements clustered on text, same links):",
            "",
            "| clustering | statements | topics | links kept |",
            "|---|---|---|---|",
        ]
        for r in baseline_rows(cfg, units, found, run_dir):
            lines.append(
                f"| {r['name']} | {r['statements']} | {r['topics']} | {r['links_kept']} of "
                f"{r['links']} ({pct(r['links_kept'], r['links'])}) |"
            )
        ev = evidence_rows(cfg, units, run_dir)
        lines += [
            "",
            f"Evidence: of {ev['typed_third_party']} typed third-party statements, attached at "
            "cosine threshold "
            + ", ".join(f"{t}: {ev[t]}" for t in ("0.3", "0.4", "0.5", "0.6", "0.7"))
            + ".",
            "",
        ]
        lines += outlier_lines(units, run_dir)
        lines += review_lines(run_dir)
        lines += evidence_link_lines(run_dir)
    text = "\n".join(lines)
    print(text)
    if args.out:
        args.out.write_text(text)


if __name__ == "__main__":
    main()

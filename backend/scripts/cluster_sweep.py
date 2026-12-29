"""Compare clustering settings on a finished run, without any model call.

Usage: python scripts/cluster_sweep.py ../cases/<case_id> [--set key=value ...] ...

Each `--set` group is one setting to try, on top of the case's thresholds. Values are read as
YAML, so `max_topics=null` and `kmeans_max_distance=0.9` work. Without `--set`, a fixed list of
settings is tried. The statements come from runs/<case_id>/case.json and the embeddings from
the run's cache. Topic naming is a model call and is not done here, so groups that naming
would later move to "No topic" are still counted as topics.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tg import topics  # noqa: E402
from tg.pipeline import ROOT, load_config  # noqa: E402
from tg.schema import CaseConfig, Unit  # noqa: E402

DEFAULT_SETTINGS: list[dict] = [
    {"cluster_method": "agglomerative", "min_topic_size": 2},
    {"cluster_method": "agglomerative", "min_topic_size": 5},
    {"cluster_method": "hdbscan", "min_topic_size": 3},
    {"cluster_method": "hdbscan", "min_topic_size": 5},
    {"cluster_method": "kmeans", "max_topics": 20, "kmeans_max_distance": 0.9},
    {"cluster_method": "kmeans", "max_topics": 20, "kmeans_max_distance": 0.85},
]


def parse_setting(pairs: list[str]) -> dict:
    """Return the threshold overrides of one `--set` group, with values read as YAML."""
    setting = {}
    for pair in pairs:
        key, _, value = pair.partition("=")
        setting[key] = yaml.safe_load(value)
    return setting


def main(argv: list[str] | None = None) -> None:
    """Print the number of topics, the size of No topic, and the largest topics per setting."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_dir", type=Path)
    parser.add_argument("--set", action="append", nargs="+", default=[], metavar="KEY=VALUE")
    args = parser.parse_args(argv)
    cfg, _ = load_config(args.case_dir.resolve())
    run_dir = ROOT / "runs" / cfg.case_id
    case = json.loads((run_dir / "case.json").read_text())
    units = [Unit.model_validate(u) for u in case["units"]]
    vectors = topics.embed(cfg, units, run_dir)
    settings = [parse_setting(pairs) for pairs in args.set] or DEFAULT_SETTINGS
    base = cfg.model_dump()
    print(f"{cfg.case_id}: {len(units)} statements")
    for setting in settings:
        trial = CaseConfig.model_validate(
            {**base, "thresholds": {**base["thresholds"], **setting}}
        ).thresholds
        labels = topics.cluster(cfg.model_copy(update={"thresholds": trial}), vectors)
        kept, _ = topics.limit_groups(labels, trial.min_topic_size, trial.max_topics)
        no_topic = len(units) - sum(map(len, kept))
        sizes = [len(g) for g in kept]
        print(f"{setting}: {len(kept)} topics, {no_topic} in No topic, largest {sizes[:8]}")


if __name__ == "__main__":
    main()

"""Tests of the config check and of the review API: rejections, corrections, checks, notes."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.fake_llm import FakeClient
from tg import api, pipeline

BASE = """
case_id: cfgtest
title: t
parties: {{ A: a, B: b }}
run_type: {run_type}
documents_confirmed: {confirmed}
actors:
  a: {{ name: A, side: A }}
  b: {{ name: B, side: {b_side} }}
documents: []
thresholds:
  cluster_distance: 0.7
  topic_centroid_cos: 0.4
  fallback_trigger_pairs: 400
  fallback_k: 5
"""


@pytest.mark.parametrize(
    "run_type,confirmed,b_side",
    [
        pytest.param("preparation", "false", "B", id="unconfirmed_documents"),
        pytest.param("demo", "false", "third", id="party_b_on_wrong_side"),
    ],
)
def test_bad_config_stops_before_any_llm_call(
    tmp_path: Path, run_type: str, confirmed: str, b_side: str
) -> None:
    """An invalid config ends the run before the model is called."""
    (tmp_path / "config.yaml").write_text(
        BASE.format(run_type=run_type, confirmed=confirmed, b_side=b_side)
    )
    client = FakeClient()
    with pytest.raises(SystemExit):
        pipeline.run(tmp_path, client=client)
    assert client.calls == []


def write_case(
    runs: Path, units_text: list[str], label: str = "conflicts", offset: int = 0
) -> None:
    """Write a case "c" with two units and one relation between them.

    Args:
        runs: The runs folder.
        units_text: The texts of the two units.
        label: The relation's label.
        offset: Added to the unit and relation numbers, as a rerun that renumbers would do.
    """
    case = {
        "units": [
            {
                "id": f"u{1 + offset}",
                "doc": "d",
                "start": 0,
                "end": len(units_text[0]),
                "text": units_text[0],
            },
            {
                "id": f"u{2 + offset}",
                "doc": "d",
                "start": 50,
                "end": 50 + len(units_text[1]),
                "text": units_text[1],
            },
        ],
        "relations": [
            {
                "id": f"r{7 + offset}",
                "a": f"u{1 + offset}",
                "b": f"u{2 + offset}",
                "layer": "position",
                "group": "cross_party",
                "label": label,
            }
        ],
    }
    (runs / "c").mkdir(parents=True, exist_ok=True)
    (runs / "c" / "case.json").write_text(json.dumps(case))


def test_rejection_survives_new_ids_but_not_changed_passages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rejection follows a relation to new IDs, but not to a changed text or label."""
    monkeypatch.setattr(api, "RUNS", tmp_path)
    client = TestClient(api.app)
    write_case(tmp_path, ["We need 30 days.", "We insist on 60 days."])
    assert client.post("/api/rejections/c", json={"relation_id": "r7"}).status_code == 200

    write_case(tmp_path, ["We need 30 days.", "We insist on 60 days."], offset=10)
    assert client.get("/api/rejections/c").json()[0]["applies_to"] == "r17"

    write_case(tmp_path, ["We need 30 days.", "We insist on 90 days."], offset=10)
    assert client.get("/api/rejections/c").json()[0]["applies_to"] is None

    write_case(
        tmp_path, ["We need 30 days.", "We insist on 60 days."], label="different_preferences"
    )
    assert client.get("/api/rejections/c").json()[0]["applies_to"] is None


def test_rejection_can_be_undone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A rejection can be deleted once. A second delete is a 404."""
    monkeypatch.setattr(api, "RUNS", tmp_path)
    client = TestClient(api.app)
    write_case(tmp_path, ["We need 30 days.", "We insist on 60 days."])
    client.post("/api/rejections/c", json={"relation_id": "r7"})
    assert client.delete("/api/rejections/c/r7").status_code == 200
    assert client.get("/api/rejections/c").json() == []
    assert client.delete("/api/rejections/c/r7").status_code == 404


def test_correction_survives_new_ids_and_can_be_undone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Invalid corrections are refused, a new correction replaces the old, and undo works."""
    monkeypatch.setattr(api, "RUNS", tmp_path)
    client = TestClient(api.app)
    write_case(tmp_path, ["We need 30 days.", "We insist on 60 days."])
    case = json.loads((tmp_path / "c" / "case.json").read_text())
    case.update(
        actors={"a": {"name": "A"}, "b": {"name": "B"}},
        topics=[{"id": "t1", "name": "Payment terms", "units": []}],
    )
    (tmp_path / "c" / "case.json").write_text(json.dumps(case))

    assert (
        client.post(
            "/api/corrections/c", json={"unit_id": "u1", "field": "described_party", "value": "zzz"}
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/corrections/c", json={"unit_id": "u1", "field": "types", "value": ["opinion"]}
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/corrections/c", json={"unit_id": "u1", "field": "described_party", "value": "b"}
        ).status_code
        == 200
    )
    client.post(
        "/api/corrections/c", json={"unit_id": "u1", "field": "described_party", "value": "a"}
    )
    stored = client.get("/api/corrections/c").json()
    assert len(stored) == 1 and stored[0]["value"] == "a" and stored[0]["applies_to"] == "u1"

    assert client.delete("/api/corrections/c/u1/described_party").status_code == 200
    assert client.get("/api/corrections/c").json() == []


def test_checks_are_stored_and_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Checking an item twice stores it once. Unchecking removes it. An empty key is refused."""
    monkeypatch.setattr(api, "RUNS", tmp_path)
    client = TestClient(api.app)
    write_case(tmp_path, ["We need 30 days.", "We insist on 60 days."])
    assert client.post(
        "/api/checks/c", json={"key": "gap|Payment|fact|B", "checked": True}
    ).json() == ["gap|Payment|fact|B"]
    assert client.post(
        "/api/checks/c", json={"key": "gap|Payment|fact|B", "checked": True}
    ).json() == ["gap|Payment|fact|B"]
    assert (
        client.post("/api/checks/c", json={"key": "gap|Payment|fact|B", "checked": False}).json()
        == []
    )
    assert client.post("/api/checks/c", json={"key": "", "checked": True}).status_code == 400


def test_notes_are_stored_and_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A blank note removes the note. A note over 5000 characters is refused."""
    monkeypatch.setattr(api, "RUNS", tmp_path)
    client = TestClient(api.app)
    write_case(tmp_path, ["We need 30 days.", "We insist on 60 days."])
    out = client.post(
        "/api/notes/c", json={"key": "unit|d:0:16:16", "text": "Ask about the deadline."}
    ).json()
    assert out["unit|d:0:16:16"]["text"] == "Ask about the deadline."
    assert client.post("/api/notes/c", json={"key": "unit|d:0:16:16", "text": "  "}).json() == {}
    assert client.post("/api/notes/c", json={"key": "k", "text": "x" * 5001}).status_code == 400

"""Tests of case intake: uploads, scanning, suggestions, document IDs, and run status."""

import io
import shutil
import zipfile
from pathlib import Path
from typing import Any, TypeVar

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from tg import api, intake

T = TypeVar("T", bound=BaseModel)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """Return an API client on empty cases and runs folders with the real defaults.yaml."""
    cases, runs = tmp_path / "cases", tmp_path / "runs"
    cases.mkdir()
    shutil.copy(intake.ROOT / "cases" / "defaults.yaml", cases / "defaults.yaml")
    monkeypatch.setattr(intake, "CASES", cases)
    monkeypatch.setattr(intake, "RUNS", runs)
    monkeypatch.setattr(api, "RUNS", runs)
    return TestClient(api.app)


def docx(paragraphs: list[str]) -> bytes:
    """Return a minimal Word file with one text run per paragraph."""
    body = "".join(f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>" for t in paragraphs)
    xml = (
        '<?xml version="1.0"?><w:document '
        'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


def bundle() -> bytes:
    """Return a zip with two Word files in folders, a macOS resource file, and an image."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "Commander/Voice messages.docx",
            docx(["[Transcript]", "SML: We come at dawn.", "CC: Not yet.", "SML: Then at noon."]),
        )
        z.writestr("Copy of Local news.docx", docx(["Fighting near the camp."]))
        z.writestr("__MACOSX/._x.docx", b"junk")
        z.writestr("photo.png", b"img")
    return buf.getvalue()


def test_upload_scan_and_config(env: TestClient) -> None:
    """An uploaded zip is unpacked, scanned for labels, and turned into a valid config."""
    case = env.post("/api/cases", json={"title": "Camp case"}).json()
    cid = case["id"]
    assert cid == "camp_case"
    out = env.put(
        f"/api/intake/{cid}/files", params={"path": "bundle.zip"}, content=bundle()
    ).json()
    assert sorted(out["added"]) == ["Commander/Voice messages.docx", "Copy of Local news.docx"]
    assert out["skipped"] == ["photo.png"]
    state = env.get(f"/api/intake/{cid}").json()
    files = {f["path"]: f for f in state["files"]}
    assert files["Commander/Voice messages.docx"]["labels"] == {"SML": 2}
    assert files["Copy of Local news.docx"]["name"] == "Local news"
    assert "Choose both negotiating parties." in state["problems"]

    env.post(
        f"/api/intake/{cid}",
        json={
            "parties": {"A": "cc", "B": "sml"},
            "actors": {
                "cc": {"name": "Camp Commander", "kind": "party"},
                "sml": {"name": "Militia Leader", "kind": "party"},
                "news": {"name": "Local news", "kind": "media"},
            },
            "documents": {
                "Commander/Voice messages.docx": {
                    "owner": "cc",
                    "prefixes": {"SML": "sml", "CC": "cc"},
                },
                "Copy of Local news.docx": {"owner": "news", "single_speaker": True},
            },
        },
    )
    config, problems = intake.to_config(cid)
    assert problems == []
    assert config["actors"]["news"] == {"name": "Local news", "side": "third", "kind": "media"}
    assert [d["file"] for d in config["documents"]] == [
        "docs/Commander/Voice messages.docx",
        "docs/Copy of Local news.docx",
    ]


def test_paths_cannot_leave_the_case(env: TestClient) -> None:
    """Upload paths and case IDs cannot point outside the case folder."""
    cid = env.post("/api/cases", json={"title": "x"}).json()["id"]
    r = env.put(f"/api/intake/{cid}/files", params={"path": "../../evil.txt"}, content=b"x")
    assert r.status_code == 400
    with pytest.raises(ValueError):
        intake.case_dir("../x")


def test_suggestions_fill_only_empty_fields(env: TestClient) -> None:
    """Suggestions keep user values, drop unknown and reserved actors, ignore unknown files."""
    cid = env.post("/api/cases", json={"title": "s"}).json()["id"]
    env.put(f"/api/intake/{cid}/files", params={"path": "bundle.zip"}, content=bundle())
    env.post(f"/api/intake/{cid}", json={"actors": {"cc": {"name": "My name", "kind": "party"}}})

    class FakeLLM:
        """A model client with one fixed suggestion."""

        def call(self, prompt_id: str, inputs: dict[str, Any], schema: type[T]) -> T:
            """Return the fixed suggestion, after checking that the labels are in the prompt."""
            assert "SML" in inputs["documents"]
            return schema.model_validate(
                {
                    "actors": [
                        {"id": "cc", "name": "Camp Commander", "kind": "party"},
                        {"id": "sml", "name": "Senior Militia Leader", "kind": "party"},
                        {"id": "other_actor", "name": "Other actor", "kind": "involved"},
                    ],
                    "documents": [
                        {
                            "path": "Commander/Voice messages.docx",
                            "owner": "cc",
                            "single_speaker": False,
                            "prefixes": [
                                {"label": "SML", "actor": "sml"},
                                {"label": "X", "actor": "nobody"},
                            ],
                        },
                        {
                            "path": "not/there.docx",
                            "owner": "cc",
                            "single_speaker": True,
                            "prefixes": [],
                        },
                    ],
                }
            )

    state = intake.suggest(cid, FakeLLM())
    assert state["actors"]["cc"]["name"] == "My name"
    assert state["parties"] == {"A": "cc", "B": "sml"}
    assert state["documents"]["Commander/Voice messages.docx"]["prefixes"] == {"SML": "sml"}
    assert "not/there.docx" not in state["documents"]
    assert "other_actor" not in state["actors"]


def test_interrupted_run_is_reported(env: TestClient) -> None:
    """A status file left in state "running" by a stopped server reads as interrupted."""
    (intake.RUNS / "c").mkdir(parents=True)
    (intake.RUNS / "c" / "status.json").write_text('{"state": "running"}')
    assert intake.status("c")["state"] == "interrupted"


def test_document_ids_survive_other_files_changing(env: TestClient) -> None:
    """Removing and adding files keeps other IDs and never reuses a removed one."""
    cid = env.post("/api/cases", json={"title": "ids"}).json()["id"]
    for name in ("a.txt", "b.txt"):
        env.put(
            f"/api/intake/{cid}/files", params={"path": name}, content=b"One line.\n\nAnother line."
        )
    env.get(f"/api/intake/{cid}")
    before = {p: d["id"] for p, d in intake.load(cid)["documents"].items()}
    env.delete(f"/api/intake/{cid}/files", params={"path": "a.txt"})
    env.put(f"/api/intake/{cid}/files", params={"path": "c.txt"}, content=b"Third file.")
    env.get(f"/api/intake/{cid}")
    after = {p: d["id"] for p, d in intake.load(cid)["documents"].items()}
    assert after["b.txt"] == before["b.txt"]
    assert after["c.txt"] not in before.values()


def test_invalid_intake_update_is_rejected(env: TestClient) -> None:
    """An actor without a name is refused by request validation."""
    cid = env.post("/api/cases", json={"title": "bad"}).json()["id"]
    r = env.post(f"/api/intake/{cid}", json={"actors": {"x": {"kind": "party"}}})
    assert r.status_code == 422


def test_run_without_key_is_refused(env: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the API key, a run is refused with the reason and the budget says why."""
    monkeypatch.delenv("HUIT_API_KEY", raising=False)
    cid = env.post("/api/cases", json={"title": "No key"}).json()["id"]
    env.put(
        f"/api/intake/{cid}/files",
        params={"path": "news.docx"},
        content=docx(["The camp holds 200 people."]),
    )
    env.post(
        f"/api/intake/{cid}",
        json={
            "parties": {"A": "cc", "B": "fwb"},
            "actors": {
                "cc": {"name": "Camp Commander", "kind": "party"},
                "fwb": {"name": "Food Without Borders", "kind": "party"},
            },
            "documents": {"news.docx": {"owner": "cc"}},
        },
    )
    assert intake.to_config(cid)[1] == []
    run = env.post(f"/api/intake/{cid}/run")
    assert run.status_code == 400
    assert "HUIT_API_KEY is not set" in run.json()["detail"]
    assert env.get(f"/api/intake/{cid}/status").json()["state"] != "running"
    budget = env.get("/api/budget")
    assert budget.status_code == 503
    assert "HUIT_API_KEY is not set" in budget.json()["detail"]

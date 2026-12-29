"""HTTP API: uvicorn tg.api:app --port 8770 (from backend/)."""

from __future__ import annotations

import hashlib
import json
import re
import threading
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import httpx
import yaml
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from . import intake
from .llm import LLM, InvalidOutput, read_key
from .pipeline import load_env
from .schema import LLMConfig

BEDROCK_QUOTA = "https://apis.huit.harvard.edu/ais-bedrock-llm/apigee/quota"

RUNS = Path(__file__).resolve().parents[2] / "runs"
CASE_ID = re.compile(r"^[A-Za-z0-9_-]+$")
_lock = threading.Lock()

app = FastAPI(title="Topic Graph")


def case_path(case_id: str) -> Path:
    """Return the path of the case's case.json, or raise 400 or 404."""
    if not CASE_ID.match(case_id):
        raise HTTPException(400, "invalid case id")
    path = RUNS / case_id / "case.json"
    if not path.exists():
        raise HTTPException(404, f"no case.json for {case_id}. Run the pipeline first.")
    return path


def load_case(case_id: str) -> dict:
    """Return the case's case.json."""
    return json.loads(case_path(case_id).read_text())


def passage(case: dict, unit_id: str) -> dict:
    """Return the identity of a unit's passage: document, offsets, and a hash of its text."""
    u = next(u for u in case["units"] if u["id"] == unit_id)
    return {
        "doc": u["doc"],
        "start": u["start"],
        "end": u["end"],
        "text_sha256": hashlib.sha256(u["text"].encode()).hexdigest(),
    }


def identity(case: dict, rel: dict) -> dict:
    """Return the identity of a relation that survives reruns that renumber units."""
    a, b = passage(case, rel["a"]), passage(case, rel["b"])
    return {
        "layer": rel["layer"],
        "group": rel["group"],
        "label": rel["label"],
        "passages": sorted([a, b], key=lambda p: (p["doc"], p["start"], p["end"])),
    }


def same_identity(x: dict, y: dict) -> bool:
    """Tell whether two relation identities match."""
    return all(x[k] == y[k] for k in ("layer", "group", "label", "passages"))


def rejections_path(case_id: str) -> Path:
    """Return where the case's rejected relations are stored."""
    return RUNS / case_id / "rejections.json"


def read_rejections(case_id: str) -> list[dict]:
    """Return the stored rejections of the case."""
    path = rejections_path(case_id)
    return json.loads(path.read_text()) if path.exists() else []


@app.get("/api/case/{case_id}")
def get_case(case_id: str) -> dict:
    """Return the case's case.json."""
    return load_case(case_id)


@app.get("/api/rejections/{case_id}")
def get_rejections(case_id: str) -> list[dict]:
    """Return each stored rejection with the current relation it applies to.

    `applies_to` is None when no current relation matches the rejection any more.
    """
    case = load_case(case_id)
    current = [(r["id"], identity(case, r)) for r in case["relations"]]
    out = []
    for rej in read_rejections(case_id):
        match = next((rid for rid, ident in current if same_identity(ident, rej)), None)
        out.append({**rej, "applies_to": match})
    return out


class RejectRequest(BaseModel):
    """The relation the user rejects."""

    relation_id: str


@app.post("/api/rejections/{case_id}")
def post_rejection(case_id: str, body: RejectRequest) -> dict:
    """Store a rejection of a relation by its identity. A repeated rejection is stored once."""
    case = load_case(case_id)
    rel = next((r for r in case["relations"] if r["id"] == body.relation_id), None)
    if rel is None:
        raise HTTPException(404, "unknown relation")
    record = {
        "case_id": case_id,
        **identity(case, rel),
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    with _lock:
        stored = read_rejections(case_id)
        if not any(same_identity(s, record) for s in stored):
            stored.append(record)
            rejections_path(case_id).write_text(json.dumps(stored, indent=1))
    return {**record, "applies_to": rel["id"]}


@app.delete("/api/rejections/{case_id}/{relation_id}")
def delete_rejection(case_id: str, relation_id: str) -> dict:
    """Undo a rejection. The stored record is matched by the relation's passages and label."""
    case = load_case(case_id)
    rel = next((r for r in case["relations"] if r["id"] == relation_id), None)
    if rel is None:
        raise HTTPException(404, "unknown relation")
    ident = identity(case, rel)
    with _lock:
        stored = read_rejections(case_id)
        kept = [s for s in stored if not same_identity(s, ident)]
        if len(kept) == len(stored):
            raise HTTPException(404, "no rejection for this relation")
        rejections_path(case_id).write_text(json.dumps(kept, indent=1))
    return {"removed": relation_id}


CORRECTABLE = {"types", "described_party", "topic_name"}


def corrections_path(case_id: str) -> Path:
    """Return where the case's corrections are stored.

    A correction changes the type, whose view, or the topic of one statement. It is stored by
    passage identity, like a rejection, so it survives reruns that renumber units. A
    correction whose passage no longer exists is kept and reported as not applied.
    """
    return RUNS / case_id / "corrections.json"


def read_corrections(case_id: str) -> list[dict]:
    """Return the stored corrections of the case."""
    path = corrections_path(case_id)
    return json.loads(path.read_text()) if path.exists() else []


def unit_for(case: dict, p: dict) -> str | None:
    """Return the ID of the unit with the given passage identity, or None."""
    for u in case["units"]:
        if (u["doc"], u["start"], u["end"]) == (p["doc"], p["start"], p["end"]) and hashlib.sha256(
            u["text"].encode()
        ).hexdigest() == p["text_sha256"]:
            return u["id"]
    return None


@app.get("/api/corrections/{case_id}")
def get_corrections(case_id: str) -> list[dict]:
    """Return each stored correction with the unit it applies to, or None."""
    case = load_case(case_id)
    return [{**c, "applies_to": unit_for(case, c["passage"])} for c in read_corrections(case_id)]


class CorrectRequest(BaseModel):
    """A correction of one field of one statement."""

    unit_id: str
    field: str
    value: str | list[str]


@app.post("/api/corrections/{case_id}")
def post_correction(case_id: str, body: CorrectRequest) -> dict:
    """Store a correction. A new correction of a passage and field replaces the old one."""
    if body.field not in CORRECTABLE:
        raise HTTPException(400, f"field must be one of {sorted(CORRECTABLE)}")
    case = load_case(case_id)
    if not any(u["id"] == body.unit_id for u in case["units"]):
        raise HTTPException(404, "unknown unit")
    if body.field == "types":
        if (
            not isinstance(body.value, list)
            or not body.value
            or not set(body.value) <= {"fact", "norm", "position"}
        ):
            raise HTTPException(400, "types must be a non-empty list of fact, norm, position")
    elif body.field == "described_party":
        if body.value not in case["actors"]:
            raise HTTPException(400, "unknown actor")
    elif body.value not in {t["name"] for t in case["topics"]}:
        raise HTTPException(400, "unknown topic")
    record = {
        "case_id": case_id,
        "passage": passage(case, body.unit_id),
        "field": body.field,
        "value": body.value,
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    with _lock:
        stored = [
            c
            for c in read_corrections(case_id)
            if not (c["passage"] == record["passage"] and c["field"] == record["field"])
        ]
        stored.append(record)
        corrections_path(case_id).write_text(json.dumps(stored, indent=1))
    return {**record, "applies_to": body.unit_id}


@app.delete("/api/corrections/{case_id}/{unit_id}/{field}")
def delete_correction(case_id: str, unit_id: str, field: str) -> dict:
    """Undo the correction of one field of a statement."""
    case = load_case(case_id)
    if not any(u["id"] == unit_id for u in case["units"]):
        raise HTTPException(404, "unknown unit")
    p = passage(case, unit_id)
    with _lock:
        stored = read_corrections(case_id)
        kept = [c for c in stored if not (c["passage"] == p and c["field"] == field)]
        if len(kept) == len(stored):
            raise HTTPException(404, "no correction for this statement and field")
        corrections_path(case_id).write_text(json.dumps(kept, indent=1))
    return {"removed": [unit_id, field]}


def checks_path(case_id: str) -> Path:
    """Return where the case's check marks are stored.

    A check mark is an item of the open-questions list that the user has marked as checked.
    Its key is built by the frontend from stable identities (passage hash, or topic name with
    layer and side), so it survives reruns that renumber units and topics.
    """
    return RUNS / case_id / "checks.json"


def read_checks(case_id: str) -> list[str]:
    """Return the keys of the checked items."""
    path = checks_path(case_id)
    return json.loads(path.read_text()) if path.exists() else []


@app.get("/api/checks/{case_id}")
def get_checks(case_id: str) -> list[str]:
    """Return the keys of the checked items of a processed case."""
    case_path(case_id)
    return read_checks(case_id)


class CheckRequest(BaseModel):
    """An item to mark as checked or unchecked."""

    key: str
    checked: bool


@app.post("/api/checks/{case_id}")
def post_check(case_id: str, body: CheckRequest) -> list[str]:
    """Mark an item as checked or unchecked and return the keys of all checked items."""
    case_path(case_id)
    if not body.key or len(body.key) > 500:
        raise HTTPException(400, "invalid key")
    with _lock:
        keys = [k for k in read_checks(case_id) if k != body.key]
        if body.checked:
            keys.append(body.key)
        checks_path(case_id).write_text(json.dumps(keys, indent=1))
    return keys


def notes_path(case_id: str) -> Path:
    """Return where the user's notes on statements and topics are stored.

    Keys come from the frontend, like check marks: a passage identity for a statement, the
    topic name with its first passage for a topic.
    """
    return RUNS / case_id / "notes.json"


def read_notes(case_id: str) -> dict[str, dict]:
    """Return the stored notes by key."""
    path = notes_path(case_id)
    return json.loads(path.read_text()) if path.exists() else {}


@app.get("/api/notes/{case_id}")
def get_notes(case_id: str) -> dict[str, dict]:
    """Return the notes of a processed case by key."""
    case_path(case_id)
    return read_notes(case_id)


class NoteRequest(BaseModel):
    """A note's key and text."""

    key: str
    text: str


@app.post("/api/notes/{case_id}")
def post_note(case_id: str, body: NoteRequest) -> dict[str, dict]:
    """Store a note and return all notes. A note with only whitespace removes the note."""
    case_path(case_id)
    if not body.key or len(body.key) > 500 or len(body.text) > 5000:
        raise HTTPException(400, "invalid key or text too long")
    with _lock:
        notes = read_notes(case_id)
        if body.text.strip():
            notes[body.key] = {
                "text": body.text,
                "updated": datetime.now(UTC).isoformat(timespec="seconds"),
            }
        else:
            notes.pop(body.key, None)
        notes_path(case_id).write_text(json.dumps(notes, indent=1))
    return notes


class NewCase(BaseModel):
    """The title of a new case."""

    title: str


class IntakeActor(BaseModel):
    """One actor as the setup screen edits it."""

    model_config = ConfigDict(extra="forbid")
    name: str
    kind: Literal["party", "involved", "media"] = "involved"
    suggested: bool = False


class IntakeDocument(BaseModel):
    """One document's settings as the setup screen edits them."""

    model_config = ConfigDict(extra="forbid")
    id: str | None = None
    owner: str | None = None
    single_speaker: bool = False
    prefixes: dict[str, str] = {}
    excluded: bool = False


class IntakeUpdate(BaseModel):
    """The parts of the working state the interface changed."""

    title: str | None = None
    parties: dict[Literal["A", "B"], str | None] | None = None
    actors: dict[str, IntakeActor] | None = None
    documents: dict[str, IntakeDocument] | None = None


def llm_defaults() -> LLMConfig:
    """The model settings every new case starts with."""
    return LLMConfig.model_validate(
        yaml.safe_load((intake.CASES / "defaults.yaml").read_text())["llm"]
    )


def quota() -> float | None:
    """Return the remaining HUIT budget in USD, or None when the gateway does not answer.

    The budget is shown for information only, so a gateway that cannot be reached gives None
    instead of an error. The key is never returned or logged.
    """
    cfg = llm_defaults()
    load_env(intake.CASES)
    try:
        r = httpx.get(BEDROCK_QUOTA, headers={"x-api-key": read_key(cfg.api_key_env)}, timeout=15)
    except httpx.HTTPError:
        return None
    m = re.search(r'"remaining_limit"\s*:\s*"([^"]+)"', r.text)
    return float(m.group(1)) if r.status_code == 200 and m else None


def intake_or_404(case_id: str) -> dict:
    """The working state of a case, or a 404 for an unknown or invalid case ID."""
    try:
        return intake.load(case_id)
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, f"no intake for {case_id}") from None


@app.get("/api/cases")
def get_cases() -> list[dict]:
    """All cases with their state."""
    return intake.list_cases()


@app.post("/api/cases")
def post_case(body: NewCase) -> dict:
    """Create a case from a title."""
    if not body.title.strip():
        raise HTTPException(400, "a title is needed")
    return intake.create(body.title)


@app.get("/api/intake/{case_id}")
def get_intake(case_id: str) -> dict:
    """Return the working state with the scanned files, cost estimate, problems, and status."""
    intake_or_404(case_id)
    docs = intake.scan(case_id)
    _, problems = intake.to_config(case_id)
    return {
        **intake.load(case_id),
        "files": docs,
        "estimate": intake.estimate(docs),
        "problems": problems,
        "status": intake.status(case_id),
    }


@app.put("/api/intake/{case_id}/files")
async def put_file(case_id: str, path: str, request: Request) -> dict:
    """The raw file as the request body, so no form parsing is needed. A .zip is unpacked."""
    intake_or_404(case_id)
    try:
        return intake.add_file(case_id, path, await request.body())
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except zipfile.BadZipFile:
        raise HTTPException(400, f"{path} is not a readable zip file") from None


@app.delete("/api/intake/{case_id}/files")
def delete_file(case_id: str, path: str) -> dict:
    """Remove one document from the case."""
    intake_or_404(case_id)
    try:
        intake.remove_file(case_id, path)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return {"ok": True}


@app.post("/api/intake/{case_id}")
def post_intake(case_id: str, body: IntakeUpdate) -> dict:
    """Replace the given parts of the working state. The interface sends what the user changed."""
    state = intake_or_404(case_id)
    for k, v in body.model_dump(exclude_none=True).items():
        state[k] = v
    intake.save(case_id, state)
    return get_intake(case_id)


@app.post("/api/intake/{case_id}/suggest")
def post_suggest(case_id: str) -> dict:
    """One model call that fills empty actor and author fields."""
    intake_or_404(case_id)
    cfg = llm_defaults()
    load_env(intake.CASES)
    try:
        intake.suggest(case_id, LLM(cfg, intake.RUNS / case_id))
    except InvalidOutput as e:
        raise HTTPException(
            502, intake.redact(f"suggestion failed: {e}", cfg.api_key_env)
        ) from None
    return get_intake(case_id)


@app.post("/api/intake/{case_id}/run")
def post_run(case_id: str) -> dict:
    """Start the pipeline for the case."""
    intake_or_404(case_id)
    try:
        return intake.start(case_id, quota)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


@app.get("/api/intake/{case_id}/status")
def get_status(case_id: str) -> dict:
    """The progress of the case's run."""
    intake_or_404(case_id)
    return intake.status(case_id)


@app.get("/api/budget")
def get_budget() -> dict:
    """The remaining HUIT budget, or a 503 when the API key is not set."""
    try:
        return {"remaining_usd": quota()}
    except RuntimeError as e:
        raise HTTPException(503, str(e)) from None

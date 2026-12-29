"""Case intake from the interface: create a case, add files, check them, name the actors, run.

The interface keeps its working state in cases/<id>/intake.json. When the user starts a run, the
state becomes the case's config.yaml (with cases/defaults.yaml for model and thresholds), is
validated, and the pipeline runs in a background thread. Progress is kept in memory and in
runs/<id>/status.json, so the interface can show it while the run goes on.

Each document keeps the ID it got when it was first seen. Adding or removing other files never
renumbers it, so stored checks, notes, and cached model answers stay valid.
"""

from __future__ import annotations

import io
import json
import os
import re
import threading
import zipfile
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Protocol, TypeVar

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from .llm import read_key
from .readers import SUPPORTED, UnsupportedFormat, read
from .schema import OTHER_ACTOR, UNCLEAR, CaseConfig

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "cases"
RUNS = ROOT / "runs"
CASE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
SPEAKER_LABEL = re.compile(r"^\s*([A-Z][\w .'’()-]{0,24}?)\s*:\s+\S")
SKIPPED_NAMES = ("__MACOSX/", ".DS_Store", "~$")
ZIP_UTF8_FLAG = 0x800
SIM1_USD, SIM1_PARAGRAPHS = 2.97, 149
STEP_NAMES = [
    "ingest",
    "extract",
    "classify",
    "topics",
    "candidates",
    "relations",
    "describe",
    "links",
    "issues",
]
STATUS_WRITE_EVERY = 5

T = TypeVar("T", bound=BaseModel)


class ModelCaller(Protocol):
    """The part of `tg.llm.LLM` that the suggestion step uses."""

    def call(self, prompt_id: str, inputs: dict, schema: type[T]) -> T:
        """Return the validated answer of one model call."""
        ...


def now() -> str:
    """The current UTC time, to the second."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def write_json(path: Path, data: object) -> None:
    """Write JSON through a temporary file, so a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False))
    os.replace(tmp, path)


def case_dir(case_id: str) -> Path:
    """The case folder, after checking that the ID cannot leave `cases/`."""
    if not CASE_ID.match(case_id):
        raise ValueError("invalid case id")
    return CASES / case_id


def intake_path(case_id: str) -> Path:
    """Where the interface's working state of a case is stored."""
    return case_dir(case_id) / "intake.json"


def load(case_id: str) -> dict:
    """The working state of a case. Raises FileNotFoundError for a case without intake."""
    path = intake_path(case_id)
    if not path.exists():
        raise FileNotFoundError(case_id)
    return json.loads(path.read_text())


def save(case_id: str, state: dict) -> dict:
    """Store the working state with the time of the change."""
    state["updated"] = now()
    write_json(intake_path(case_id), state)
    return state


def slug(title: str) -> str:
    """A new case ID from the title, unique among the existing case folders."""
    base = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")[:30] or "case"
    if not base[0].isalnum():
        base = "c" + base
    cid, n = base, 2
    while (CASES / cid).exists():
        cid, n = f"{base}_{n}", n + 1
    return cid


def create(title: str) -> dict:
    """Create the case folder with an empty `docs/` and an empty working state."""
    cid = slug(title)
    (case_dir(cid) / "docs").mkdir(parents=True)
    return save(
        cid,
        {
            "id": cid,
            "title": title.strip() or cid,
            "created": now(),
            "parties": {"A": None, "B": None},
            "actors": {},
            "documents": {},
        },
    )


def list_cases() -> list[dict]:
    """Return every case folder with its title and state.

    Returns:
        Per case its ID, title, whether it has been processed, whether it has an intake
        state, and whether a run is going on.
    """
    out: list[dict] = []
    for d in sorted(CASES.iterdir()) if CASES.exists() else []:
        if not d.is_dir():
            continue
        title = d.name
        if (d / "intake.json").exists():
            title = json.loads((d / "intake.json").read_text()).get("title", d.name)
        elif (d / "config.yaml").exists():
            title = (yaml.safe_load((d / "config.yaml").read_text()) or {}).get("title", d.name)
        out.append(
            {
                "id": d.name,
                "title": title,
                "processed": (RUNS / d.name / "case.json").exists(),
                "intake": (d / "intake.json").exists(),
                "running": status(d.name).get("state") == "running",
            }
        )
    return out


def safe_target(docs: Path, rel: str) -> Path:
    """The file path for `rel` inside `docs`. Raises ValueError if it would leave the folder."""
    target = (docs / rel).resolve()
    if not str(target).startswith(str(docs.resolve()) + "/"):
        raise ValueError(f"{rel}: path leaves the case folder")
    return target


def zip_name(info: zipfile.ZipInfo) -> str:
    """Return the entry's file name, with UTF-8 names stored as cp437 repaired.

    Zips that do not mark names as UTF-8 store them as cp437 bytes, which macOS and Google
    Drive fill with UTF-8. Such names are decoded back to UTF-8 when they are valid UTF-8, and
    kept as zipfile read them otherwise.
    """
    if info.flag_bits & ZIP_UTF8_FLAG:
        return info.filename
    raw = info.filename.encode("cp437")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return info.filename


def add_file(case_id: str, rel: str, data: bytes) -> dict:
    """Store one uploaded file, or unpack a .zip with its folders.

    Unsupported files are skipped and reported, so the user sees what was not taken. A zip is
    checked as a whole before any of its files is written.

    Args:
        case_id: The case.
        rel: The file's path inside the case's docs folder.
        data: The file's content.

    Returns:
        The added paths and the skipped names.

    Raises:
        ValueError: A path would leave the case folder.
        zipfile.BadZipFile: A .zip file cannot be read.
    """
    docs = case_dir(case_id) / "docs"
    if rel.lower().endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            entries = [(zip_name(info), z.read(info)) for info in z.infolist()]
    else:
        entries = [(rel, data)]
    keep, skipped = [], []
    for name, content in entries:
        if any(s in name for s in SKIPPED_NAMES) or name.endswith("/"):
            continue
        if Path(name).suffix.lower() not in SUPPORTED:
            skipped.append(name)
            continue
        keep.append((safe_target(docs, name), content))
    for target, content in keep:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    return {"added": [str(t.relative_to(docs)) for t, _ in keep], "skipped": skipped}


def remove_file(case_id: str, rel: str) -> None:
    """Delete one document file and its settings. Its ID is not given to another file."""
    target = safe_target(case_dir(case_id) / "docs", rel)
    if target.exists():
        target.unlink()
    state = load(case_id)
    removed = state["documents"].pop(rel, None)
    if removed and removed.get("id"):
        state.setdefault("retired_ids", []).append(removed["id"])
    save(case_id, state)


def clean_name(rel: str) -> str:
    """A readable document name from the file name, without "Copy of" and underscores."""
    name = Path(rel).stem
    name = re.sub(r"^Copy of\s+", "", name)
    return re.sub(r"[_\s]+", " ", name).strip()


def scan(case_id: str) -> list[dict]:
    """Read every supported file of the case once and describe it.

    The description has the file's size, a preview, and the speaker labels that occur at
    least twice at the start of a line. A read error is stored in the file's entry, so the
    interface shows it.
    """
    docs = case_dir(case_id) / "docs"
    out: list[dict] = []
    for path in sorted(p for p in docs.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED):
        rel = str(path.relative_to(docs))
        item = {
            "path": rel,
            "folder": str(Path(rel).parent) if Path(rel).parent != Path(".") else "",
            "name": clean_name(rel),
            "format": path.suffix.lower().lstrip("."),
            "bytes": path.stat().st_size,
        }
        try:
            raw = read(path)
        except (UnsupportedFormat, OSError) as e:
            item["error"] = str(e)
            out.append(item)
            continue
        lines = [line.text for page in raw.pages for line in page if line.text.strip()]
        text = "\n".join(lines)
        labels = Counter(
            m.group(1).strip() for m in (SPEAKER_LABEL.match(line) for line in lines) if m
        )
        item.update(
            chars=len(text),
            paragraphs=len(lines),
            preview=text[:700],
            labels={k: v for k, v in labels.most_common(8) if v >= 2},
        )
        out.append(item)
    return out


def estimate(scanned: list[dict]) -> dict:
    """A rough cost estimate from the paragraph count, using the cost of the first Sim 1 run."""
    paragraphs = sum(d.get("paragraphs", 0) for d in scanned)
    return {
        "paragraphs": paragraphs,
        "usd": round(paragraphs * SIM1_USD / SIM1_PARAGRAPHS, 2),
        "basis": (
            f"Sim 1: {SIM1_USD} USD for {SIM1_PARAGRAPHS} paragraphs. "
            "A rough estimate, cached calls cost nothing."
        ),
    }


def assign_ids(state: dict, scanned: list[dict]) -> bool:
    """Give every new document the next free ID. Returns whether an ID was added."""
    used = {d["id"] for d in state["documents"].values() if d.get("id")} | set(
        state.get("retired_ids", [])
    )
    numbers = [int(m.group(1)) for i in used if (m := re.fullmatch(r"d(\d+)", i))]
    nxt = max(numbers, default=0) + 1
    added = False
    for d in scanned:
        doc = state["documents"].setdefault(d["path"], {})
        if not doc.get("id"):
            doc["id"] = f"d{nxt:02d}"
            nxt += 1
            added = True
    return added


def actor_id(text: str) -> str:
    """An actor ID in the config's form: lowercase letters, digits, and underscores."""
    return re.sub(r"[^a-z0-9_]", "_", text.lower())


class SuggestedActor(BaseModel):
    """An actor the model proposes."""

    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    kind: Literal["party", "involved", "media"]


class SuggestedLabel(BaseModel):
    """A speaker label and the actor the model thinks it stands for."""

    model_config = ConfigDict(extra="forbid")
    label: str
    actor: str


class SuggestedDocument(BaseModel):
    """The model's proposal for one document."""

    model_config = ConfigDict(extra="forbid")
    path: str
    owner: str
    single_speaker: bool
    prefixes: list[SuggestedLabel]


class Suggestion(BaseModel):
    """The whole answer of the suggestion call."""

    model_config = ConfigDict(extra="forbid")
    actors: list[SuggestedActor]
    documents: list[SuggestedDocument]


def suggest(case_id: str, llm: ModelCaller) -> dict:
    """Ask the model once for actors, document owners, and speaker labels.

    The result fills empty fields only, so nothing the user has set is overwritten. Suggested
    actors with a reserved ID ("other_actor", "unclear") are dropped, since a config with them
    is refused. Labels can
    only point to listed actors, since a speaker label must name who speaks.

    Args:
        case_id: The case.
        llm: The model client.

    Returns:
        The saved working state.
    """
    scanned = [d for d in scan(case_id) if "error" not in d]
    listing = "\n\n".join(
        f"[{d['path']}] folder: {d['folder'] or '(none)'}\n"
        f"speaker labels: {', '.join(d['labels']) or 'none'}\n"
        f"first lines:\n{d['preview'][:600]}"
        for d in scanned
    )
    out = llm.call("intake_suggest_v1", {"documents": listing}, Suggestion)
    state = load(case_id)
    ids = {actor_id(a.id): a for a in out.actors if actor_id(a.id) not in (OTHER_ACTOR, UNCLEAR)}
    for aid, a in ids.items():
        state["actors"].setdefault(aid, {"name": a.name, "kind": a.kind, "suggested": True})
    listed = set(state["actors"])
    paths = {s["path"] for s in scanned}
    for d in out.documents:
        if d.path not in paths:
            continue
        doc = state["documents"].setdefault(d.path, {})
        owner = actor_id(d.owner)
        doc.setdefault("owner", owner if owner in listed else OTHER_ACTOR)
        doc.setdefault("single_speaker", d.single_speaker)
        doc.setdefault(
            "prefixes",
            {p.label: actor_id(p.actor) for p in d.prefixes if actor_id(p.actor) in listed},
        )
    if not state["parties"].get("A") and not state["parties"].get("B"):
        parties = [aid for aid, a in ids.items() if a.kind == "party"][:2]
        for side, aid in zip(("A", "B"), parties, strict=False):
            state["parties"][side] = aid
    state["suggested"] = now()
    return save(case_id, state)


def to_config(case_id: str) -> tuple[dict, list[str]]:
    """Build the config the pipeline reads from the working state.

    New documents get their IDs here, and the state is saved when that happens.

    Returns:
        The config and the problems that stop a run.
    """
    state = load(case_id)
    scanned = [d for d in scan(case_id) if "error" not in d]
    if assign_ids(state, scanned):
        save(case_id, state)
    defaults = yaml.safe_load((CASES / "defaults.yaml").read_text())
    problems: list[str] = []
    a_id, b_id = state["parties"].get("A"), state["parties"].get("B")
    if not a_id or not b_id:
        problems.append("Choose both negotiating parties.")
    if a_id and a_id == b_id:
        problems.append("The two parties must be different actors.")
    actors: dict[str, dict[str, str]] = {}
    for aid, a in state["actors"].items():
        side = "A" if aid == a_id else "B" if aid == b_id else "third"
        kind = (
            "party"
            if side in ("A", "B")
            else ("involved" if a.get("kind") == "party" else a.get("kind", "involved"))
        )
        actors[aid] = {"name": a["name"], "side": side, "kind": kind}
    if not scanned:
        problems.append("Add at least one readable document.")
    documents = []
    for d in scanned:
        doc = state["documents"][d["path"]]
        if doc.get("excluded"):
            continue
        owner = doc.get("owner") or OTHER_ACTOR
        if owner != OTHER_ACTOR and owner not in actors:
            problems.append(f"{d['name']}: the author {owner} is not in the actor list.")
        entry = {
            "id": doc["id"],
            "file": f"docs/{d['path']}",
            "source_owner": owner,
            "name": d["name"],
        }
        if doc.get("single_speaker"):
            entry["single_speaker"] = True
        prefixes = {k: v for k, v in (doc.get("prefixes") or {}).items() if v}
        for label, actor in prefixes.items():
            if actor not in actors:
                problems.append(
                    f"{d['name']}: label {label} points to {actor}, which is not in the actor list."
                )
        if prefixes:
            entry["speaker_prefixes"] = prefixes
        documents.append(entry)
    config = {
        "case_id": case_id,
        "title": state["title"],
        "parties": {"A": a_id, "B": b_id},
        **{k: defaults[k] for k in ("run_type", "documents_confirmed")},
        "actors": actors,
        "documents": documents,
        **{k: v for k, v in defaults.items() if k not in ("run_type", "documents_confirmed")},
    }
    if not problems:
        try:
            CaseConfig.model_validate(config)
        except ValidationError as e:
            problems.extend(
                f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()
            )
    return config, problems


_status: dict[str, dict] = {}
_lock = threading.Lock()


def status_path(case_id: str) -> Path:
    """Where the progress of a case's run is stored."""
    case_dir(case_id)
    return RUNS / case_id / "status.json"


def status(case_id: str) -> dict:
    """Return the progress of the case's run.

    A status file left in state "running" by a server that has stopped is reported as
    interrupted, since no thread is working on it any more.
    """
    with _lock:
        if case_id in _status:
            return json.loads(json.dumps(_status[case_id]))
    path = status_path(case_id)
    if not path.exists():
        return {"state": "idle"}
    st = json.loads(path.read_text())
    if st.get("state") == "running":
        st["state"] = "interrupted"
        st["error"] = (
            "The server stopped during the run. Start it again, finished calls are cached."
        )
    return st


def redact(text: str, secret_env: str) -> str:
    """The text with the API key replaced, for errors that are stored or shown."""
    secret = os.environ.get(secret_env, "").strip()
    return text.replace(secret, "<redacted>") if secret else text


def start(case_id: str, quota: Callable[[], float | None]) -> dict:
    """Write config.yaml and run the pipeline in a background thread.

    A second start while a run is going on returns the running status.

    Args:
        case_id: The case.
        quota: Returns the remaining budget, read before and after the run.

    Returns:
        The run status.

    Raises:
        ValueError: The working state has problems that stop a run, or the API key is not set.
    """
    from . import pipeline

    config, problems = to_config(case_id)
    if problems:
        raise ValueError("; ".join(problems))
    key_env = config["llm"]["api_key_env"]
    pipeline.load_env(case_dir(case_id))
    try:
        read_key(key_env)
    except RuntimeError as e:
        raise ValueError(str(e)) from None
    with _lock:
        if case_id in _status and _status[case_id]["state"] == "running":
            return json.loads(json.dumps(_status[case_id]))
        st = {
            "state": "running",
            "started": now(),
            "step": None,
            "steps": {s: {"done": 0, "total": None} for s in STEP_NAMES},
            "counts": {},
            "topics": [],
            "error": None,
            "budget_before": None,
        }
        _status[case_id] = st
    (case_dir(case_id) / "config.yaml").write_text(
        yaml.safe_dump(config, sort_keys=False, allow_unicode=True)
    )

    def report(**event: object) -> None:
        """Record a progress event and write the status file at most every few ticks."""
        with _lock:
            if "step" in event:
                st["step"] = event["step"]
                st["steps"][event["step"]]["total"] = event.get("total")
            if "tick" in event and st["step"]:
                st["steps"][st["step"]]["done"] += 1
            for k in ("documents", "paragraphs", "statements", "relations"):
                if k in event:
                    st["counts"][k] = event[k]
            if "topics" in event:
                st["topics"] = event["topics"]
            done = st["steps"].get(st["step"] or "", {}).get("done", 0)
            if "tick" not in event or done % STATUS_WRITE_EVERY == 0:
                write_json(status_path(case_id), st)

    def work() -> None:
        """Run the pipeline in the background thread and record its outcome in the status.

        This thread is the last place that can tell the user why a run failed. A broad except
        is used on purpose: any error is recorded in the status, with the key removed, before
        the thread ends. Otherwise the failure would only reach the server's stderr.
        """
        budget = quota()
        with _lock:
            st["budget_before"] = budget
        try:
            pipeline.load_env(case_dir(case_id))
            pipeline.run(case_dir(case_id), report=report)
            outcome = {"state": "done", "step": None}
        except Exception as e:  # noqa: BLE001
            outcome = {"state": "failed", "error": redact(f"{type(e).__name__}: {e}", key_env)}
        after = quota()
        with _lock:
            st.update(outcome, finished=now(), budget_after=after)
            write_json(status_path(case_id), st)

    threading.Thread(target=work, daemon=True, name=f"run-{case_id}").start()
    return status(case_id)

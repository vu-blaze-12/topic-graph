"""A fake Claude client for tests and fixtures. Its answers come from crude keyword rules.

Output made with it is test data only. case.json records the model name "fake".
"""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any

ID = re.compile(r"^\[([^\]]+)\]")


def _group(match: re.Match[str] | None) -> str:
    """Return the first group of a match the fake relies on.

    Raises:
        AssertionError: The prompt did not have the expected form.
    """
    assert match is not None, "the prompt does not have the form the fake expects"
    return match.group(1)


def _usage() -> SimpleNamespace:
    """Return fixed token counts."""
    return SimpleNamespace(
        input_tokens=100, output_tokens=20, cache_read_input_tokens=0, cache_creation_input_tokens=0
    )


def _item(kwargs: dict[str, Any]) -> str:
    """Return the item part of a request: the last content block."""
    return kwargs["messages"][0]["content"][-1]["text"]


def _context(kwargs: dict[str, Any]) -> str:
    """Return the context part of a request, or an empty string if it has none."""
    content = kwargs["messages"][0]["content"]
    return content[0]["text"] if len(content) > 1 else ""


class FakeMessages:
    """The `messages` part of the fake client."""

    def __init__(self, owner: FakeClient) -> None:
        """Keep the client that records the calls."""
        self.owner = owner

    def parse(self, **kwargs: Any) -> SimpleNamespace:
        """Record the request and answer it by the output schema's name.

        Raises:
            AssertionError: The schema is not one the pipeline uses.
        """
        self.owner.calls.append(kwargs)
        schema = kwargs["output_format"]
        name = schema.__name__
        item = _item(kwargs)
        lines = [line for line in item.splitlines() if ID.match(line)]
        if name == "TypeAttrOut":
            blocks = re.findall(r"Unit ID: .*?(?=\n\nUnit ID: |\Z)", item, re.S)
            lines = []
            for block in blocks:
                uid = _group(re.match(r"Unit ID: (\S+)", block))
                code = re.search(r"Speaker set by code: (\w+)", block)
                text = block.split("Text: ", 1)[-1]
                lines.append(
                    f"[{uid}]"
                    + (f" (Speaker set by code: {code.group(1)})" if code else "")
                    + " "
                    + text
                )
        if name == "ExtractOut":
            claims, skipped = [], []
            for line in lines:
                sid = _group(ID.match(line))
                text = line.split("] ", 1)[-1]
                if len(text.split()) <= 3 or text.lower().startswith(
                    ("thank", "welcome", "joining us")
                ):
                    skipped.append({"segment": sid, "reason": "greeting_or_procedure"})
                else:
                    claims.append({"segments": [sid]})
            data = {"claims": claims, "skipped": skipped}
        elif name == "TypeAttrOut":
            actors = re.findall(r"^- (\w+): (.+)$", _context(kwargs), re.M)
            entries = []
            for line in lines:
                uid = _group(ID.match(line))
                text = line.split("] ", 1)[-1].lower()
                code = re.search(r"Speaker set by code: (\w+)", line)
                types = (
                    ["norm"]
                    if " should " in text
                    else ["position"]
                    if re.search(r"\b(need|must|demand|require|want|insist)", text)
                    else ["fact"]
                )
                party = code.group(1) if code else "unclear"
                for aid, aname in actors:
                    words = [w for w in re.findall(r"\w+", aname.lower()) if len(w) > 4]
                    if (
                        aid not in ("other_actor", "unclear")
                        and words
                        and any(w in text for w in words)
                    ):
                        party = aid
                        break
                entries.append(
                    {
                        "unit": uid,
                        "types": types,
                        "type_status": "ok",
                        "speaker": code.group(1) if code else party,
                        "described_party": party,
                    }
                )
            data = {"entries": entries}
        elif name == "SplitOut":
            paragraph = _group(re.search(r"<paragraph>\n(.*)\n</paragraph>", item, re.S))
            data = {"sentences": re.split(r"(?<=[.!?])\s+", paragraph)}
        elif name == "TopicName":
            words = re.findall(r"[A-Za-z]{5,}", item)
            data = {
                "name": " ".join(w.capitalize() for w in words[:2]) or "Topic",
                "shared_subject": True,
            }
        elif name == "RelationOut":
            labels = _group(re.search(r"Allowed labels: (.+)", _context(kwargs))).split(", ")
            data = {
                "labels": [
                    {"partner": _group(ID.match(line)), "label": labels[i % len(labels)]}
                    for i, line in enumerate(lines)
                ]
            }
        elif name == "DescribeOut":
            entries = []
            for line in lines:
                words = re.findall(r"[a-z]{5,}", line.split("] ", 1)[-1].lower())
                entries.append(
                    {"unit": _group(ID.match(line)), "descriptor": " ".join(words[:2]) or "general"}
                )
            data = {"entries": entries}
        elif name == "LinkOut":
            labels = []
            for line in lines:
                text = line.split(") ", 1)[-1].lower()
                label = (
                    "conflict"
                    if re.search(r"\b(not|refuse|reject|never|cannot)\b", text)
                    else "agreement"
                    if re.search(r"\b(agree|support|accept)", text)
                    else "unrelated"
                )
                labels.append({"partner": _group(ID.match(line)), "label": label})
            data = {"labels": labels}
        elif name == "ProposeOut":
            a_ids = [_group(ID.match(line)) for line in lines if line.startswith("[A")]
            b_ids = [_group(ID.match(line)) for line in lines if line.startswith("[B")]
            pairs = [{"a": a, "b": b} for a in a_ids for b in b_ids]
            data = {"pairs": [*pairs, {"a": "A1", "b": "B99"}, *pairs[:1]]}
        elif name == "ReviewOut":
            first_topic = _group(re.search(r"^(t\d+): ", _context(kwargs) + item, re.M))
            entries = []
            for line in lines:
                text = line.split("] ", 1)[-1].lower()
                topic = first_topic if "clinic" in text else "none"
                entries.append({"unit": _group(ID.match(line)), "topic": topic})
            data = {"entries": entries}
        elif name == "EvidenceLinkOut":
            entries = []
            for line in lines:
                if not line.startswith("[E"):
                    continue
                text = line.split("] ", 1)[-1].lower()
                hit = "clinic" in text
                entries.append(
                    {
                        "unit": _group(ID.match(line)),
                        "partner": "P1" if hit else "none",
                        "label": "supports" if hit else "none",
                    }
                )
            data = {"entries": entries}
        else:
            raise AssertionError(f"unexpected schema {name}")
        parsed = schema.model_validate(data)
        return SimpleNamespace(
            stop_reason="end_turn", parsed_output=parsed, usage=_usage(), model="fake"
        )


class FakeClient:
    """A stand-in for the Bedrock client that records every request in `calls`."""

    def __init__(self) -> None:
        """Start with no recorded calls."""
        self.calls: list[dict[str, Any]] = []
        self.messages = FakeMessages(self)

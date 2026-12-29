"""Case config and the case.json data contract."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Side = Literal["A", "B", "third", "shared"]
Layer = Literal["fact", "norm", "position"]
Group = Literal["cross_party", "context", "same_party"]
TypeStatus = Literal["ok", "unclear", "other"]
SkipReason = Literal[
    "greeting_or_procedure", "narrative_no_claim", "heading_only", "backchannel", "other"
]

OTHER_ACTOR = "other_actor"
UNCLEAR = "unclear"

LAYER_LABELS: dict[str, list[str]] = {
    "fact": ["same_claim", "contradicts"],
    "norm": ["converges", "diverges"],
    "position": ["compatible", "conflicts", "different_preferences"],
}
COMMON_LABELS = ["no_relation", "unclear"]
FACT_CHECK_LABELS = ["same_claim", "contradicts", "no_relation", "unclear"]


def allowed_labels(layer: str, group: str) -> list[str]:
    """Return the relation labels allowed for a layer and pair group.

    Cross-party pairs get the layer's own labels. Context and same-party pairs are factual
    consistency checks only, so they get the fact labels whatever their layer.
    """
    if group == "cross_party":
        return LAYER_LABELS[layer] + COMMON_LABELS
    return FACT_CHECK_LABELS


class Strict(BaseModel):
    """Base model that rejects unknown fields."""

    model_config = ConfigDict(extra="forbid")


class Actor(Strict):
    """An actor of the case.

    `kind` is "party" for a negotiating party, "involved" for an actor in the situation
    (officials, organizations, affected groups), and "media" for one that reports on it
    (news, press, podcasts, public posts).
    """

    name: str
    side: Side
    kind: Literal["party", "involved", "media"] = "involved"


class DocumentConfig(Strict):
    """One document of the case config: its file, owner, and speaker labels."""

    id: str
    file: str
    source_owner: str
    name: str | None = None
    single_speaker: bool = False
    speaker_prefixes: dict[str, str] = Field(default_factory=dict)


class IngestConfig(Strict):
    """How ingest cleans documents and splits paragraphs into sentences.

    `page_header_pattern`, `page_header_lines` and `provenance_pattern` describe lines that are
    removed. `splitter` chooses who splits a paragraph into sentences: "llm" asks the model,
    "pysbd" uses the rule-based pysbd library. pysbd stays available to compare the two.
    `split_prompt` is the model's prompt. "split_v2" also keeps a record, such as a log entry,
    together and never leaves a bare number or field as its own piece.
    """

    splitter: Literal["llm", "pysbd"] = "llm"
    split_prompt: Literal["split_v1", "split_v2"] = "split_v2"
    page_header_pattern: str | None = None
    page_header_lines: int = 0
    provenance_pattern: str | None = None


class LLMConfig(Strict):
    """Model and provider settings.

    The provider "huit_bedrock" is Harvard's HUIT gateway to Amazon Bedrock (x-api-key header,
    Bedrock model IDs). `api_key_env` is the name of the environment variable that holds the
    key, never the key itself.
    """

    provider: Literal["huit_bedrock"] = "huit_bedrock"
    base_url: str | None = "https://apis.huit.harvard.edu/ais-bedrock-llm/v2"
    api_key_env: str = "HUIT_API_KEY"
    model: str = "us.anthropic.claude-opus-5-5"
    effort: Literal["low", "medium", "high", "xhigh", "max"] = "low"
    concurrency: int = 8
    max_tokens: int = 16000


class Thresholds(Strict):
    """Clustering and candidate-selection thresholds.

    `cluster_method` chooses how statements are grouped into topics:

    - "agglomerative": a tree cut at `cluster_distance`, with `cluster_linkage`.
    - "hdbscan": density clustering. It marks statements in sparse regions as outliers itself.
      The vectors are first reduced to `hdbscan_dims` dimensions with PCA (None keeps all).
    - "kmeans": exactly `max_topics` groups. A statement farther than `kmeans_max_distance`
      from its group's center (Euclidean, on unit vectors) is an outlier.

    For every method, a group with fewer than `min_topic_size` statements is not a topic, and
    only the `max_topics` largest groups are kept. Outliers and the statements of dropped
    groups go to the "No topic" group instead of being forced into a topic.
    """

    cluster_method: Literal["agglomerative", "hdbscan", "kmeans"] = "agglomerative"
    cluster_linkage: Literal["ward", "average"] = "ward"
    cluster_distance: float = 1.8
    min_topic_size: int = Field(default=2, ge=1)
    max_topics: int | None = Field(default=None, ge=1)
    hdbscan_dims: int | None = Field(default=5, ge=2)
    kmeans_max_distance: float | None = None
    issue_distance: float = 2.6
    topic_centroid_cos: float
    fallback_trigger_pairs: int
    fallback_k: int

    @model_validator(mode="after")
    def check_method(self) -> Thresholds:
        """Require `max_topics` for k-means, which needs the number of groups up front.

        Raises:
            ValueError: The method is "kmeans" and `max_topics` is not set.
        """
        if self.cluster_method == "kmeans" and self.max_topics is None:
            raise ValueError("cluster_method 'kmeans' needs max_topics")
        return self


class Options(Strict):
    """Optional pipeline behavior."""

    same_party_links: bool = False


class IssueSettings(Strict):
    """Settings of the relations-first pipeline. `tg/issues.py` describes the steps.

    `mode` "topics_first" keeps the older pipeline. `embed_on` is what is embedded for pairing
    and clustering: the subject, the text, or the mean of both. `pair_k` is the number of
    nearest statements of the other party, and all A-B pairs are labeled when there are at most
    `all_pairs_cap`. `pair_prompt` "pair_v2" only allows a confirmed label between statements on
    the same concrete matter. With `label_votes` above 1 each pair is labeled that many times
    and keeps the majority label, otherwise "unclear". `role_card_docs` lists each party's role
    card documents. With `outlier_max_cos` set, a party statement without a confirmed link goes
    to no topic when its cosine similarity to its topic's centroid is below that value. With
    `review_background`, the model checks every typed third-party statement against the topics
    and one it places in a topic becomes evidence there, even below `evidence_min_cos`. With
    `link_evidence`, each evidence statement is tied to the one party statement of its topic it
    supports or contradicts, if any (`tg/evidence_links.py`). With `propose_pairs` above 0, the
    model reads the whole case and proposes up to that many A-B pairs, which are labeled like the
    nearest pairs. With `propose_prompt` "propose_v2" the model also gets the pairs of the
    nearest-neighbour search and is asked for pairs that search missed.
    """

    mode: Literal["topics_first", "relations_first"] = "topics_first"
    embed_on: Literal["descriptor", "text", "both"] = "both"
    pair_k: int = Field(default=5, ge=1)
    all_pairs_cap: int = Field(default=1500, ge=0)
    min_topics: int = Field(default=5, ge=1)
    max_topics: int = Field(default=20, ge=1)
    max_no_topic_share: float = Field(default=0.15, ge=0, le=1)
    evidence_min_cos: float = 0.5
    selection_rule: Literal["most_links", "most_contested"] = "most_contested"
    role_card_docs: dict[Literal["A", "B"], list[str]] = Field(default_factory=dict)
    min_topic_size: int = Field(default=3, ge=1)
    max_topic_share: float = Field(default=0.3, gt=0, le=1)
    pair_prompt: Literal["pair_v1", "pair_v2"] = "pair_v1"
    label_votes: int = Field(default=1, ge=1)
    outlier_max_cos: float | None = None
    review_background: bool = False
    link_evidence: bool = False
    propose_pairs: int = Field(default=0, ge=0)
    propose_prompt: Literal["propose_v1", "propose_v2"] = "propose_v2"


class CaseConfig(Strict):
    """The config.yaml of a case."""

    case_id: str
    title: str
    parties: dict[Literal["A", "B"], str]
    run_type: Literal["preparation", "demo"]
    documents_confirmed: bool
    actors: dict[str, Actor]
    ingest: IngestConfig = Field(default_factory=IngestConfig)
    documents: list[DocumentConfig]
    llm: LLMConfig = Field(default_factory=LLMConfig)
    embedding_model: str = "all-mpnet-base-v2"
    thresholds: Thresholds
    options: Options = Field(default_factory=Options)
    issues: IssueSettings = Field(default_factory=IssueSettings)

    @model_validator(mode="after")
    def check(self) -> CaseConfig:
        """Collect every consistency problem of the config and raise them together.

        Raises:
            ValueError: The config has at least one problem.
        """
        problems = []
        for side in ("A", "B"):
            actor = self.parties.get(side)
            if not actor:
                problems.append(f"parties.{side} is missing")
            elif actor not in self.actors:
                problems.append(f"parties.{side} '{actor}' is not a configured actor")
            elif self.actors[actor].side != side:
                problems.append(f"actor '{actor}' must have side {side}")
        if self.run_type == "preparation" and not self.documents_confirmed:
            problems.append("run_type is 'preparation' but documents_confirmed is not true")
        if OTHER_ACTOR in self.actors or UNCLEAR in self.actors:
            problems.append(f"'{OTHER_ACTOR}' and '{UNCLEAR}' are reserved actor IDs")
        ids = [d.id for d in self.documents]
        if len(ids) != len(set(ids)):
            problems.append("document IDs must be unique")
        for d in self.documents:
            if d.source_owner != OTHER_ACTOR and d.source_owner not in self.actors:
                problems.append(
                    f"document {d.id}: source_owner '{d.source_owner}' is not a configured actor"
                )
            for prefix, actor in d.speaker_prefixes.items():
                if actor not in self.actors:
                    problems.append(
                        f"document {d.id}: speaker prefix '{prefix}' "
                        f"maps to unknown actor '{actor}'"
                    )
        if problems:
            raise ValueError("Config check failed:\n- " + "\n- ".join(problems))
        return self

    def side_of(self, actor: str) -> str | None:
        """Return the side of an actor ID, "third" for an unlisted actor, or None if unknown."""
        if actor == OTHER_ACTOR:
            return "third"
        if actor in self.actors:
            return self.actors[actor].side
        return None


class Flag(Strict):
    """A review note on a unit or relation."""

    kind: str
    note: str


class RemovedLine(Strict):
    """A line that ingest removed from a document, with the reason."""

    page: int | None
    text: str
    reason: Literal["page_header", "running_header", "running_footer", "page_number", "provenance"]


class Document(Strict):
    """A document as ingested: its cleaned text and what was removed from it."""

    id: str
    name: str
    file: str
    format: str
    source_owner: str
    provenance: str | None
    removed_lines: list[RemovedLine]
    pages_without_text: list[int] = Field(default_factory=list)
    text: str


class Paragraph(Strict):
    """A paragraph of a document, as character offsets into its text."""

    id: str
    doc: str
    index: int
    page: int | None
    start: int
    end: int
    heading_like: bool = False
    list_item: bool = False
    speaker_turn: str | None = None


class Segment(Strict):
    """A sentence of a paragraph and what extraction decided about it."""

    id: str
    doc: str
    paragraph: str
    page: int | None
    start: int
    end: int
    extraction: Literal["unit", "skipped", "pending"] = "pending"
    skip_reason: SkipReason | None = None
    possibly_missed: bool = False


class Unit(Strict):
    """A statement: one or more consecutive sentences with their type and attribution.

    `placed_by` says what made an evidence statement part of its topic: the similarity to the
    topic or the model's background review. `outlier` marks a party statement that went to no
    topic because it has no confirmed link and lies far from its topic.
    """

    id: str
    doc: str
    paragraph: str
    segments: list[str]
    start: int
    end: int
    text: str
    page: int | None
    types: list[Layer] = Field(default_factory=list)
    type_status: TypeStatus = "unclear"
    topic: str | None = None
    source_owner: str
    speaker: str = UNCLEAR
    speaker_method: Literal["code", "llm"] | None = None
    described_party: str = UNCLEAR
    side: str | None = None
    is_report: bool = False
    duplicate_of: str | None = None
    flags: list[Flag] = Field(default_factory=list)
    descriptor: str | None = None
    role: Literal["party", "evidence", "background"] | None = None
    placed_by: Literal["similarity", "model"] | None = None
    outlier: bool = False


NO_TOPIC = "none"
NO_TOPIC_NAME = "No topic"


LinkLabel = Literal["conflict", "different_preference", "agreement", "unrelated", "unclear"]
DISAGREEMENT_LABELS = ("conflict", "different_preference")
CONFIRMED_LABELS = ("conflict", "different_preference", "agreement")


class Link(Strict):
    """A labeled pair of one party A statement and one party B statement.

    `similarity` is the cosine similarity of the two statements in the space they were paired
    in. `nearest` is True when the pair came from the nearest-neighbour search and False when
    all A-B pairs were labeled and this one is not among the nearest.
    """

    id: str
    a: str
    b: str
    label: LinkLabel
    votes: list[LinkLabel] = Field(default_factory=list)
    similarity: float
    nearest: bool = True
    proposed: bool = False


class Problem(Strict):
    """A model call that failed in a run, so its items went on without its answer.

    `items` are the IDs of the paragraphs, statements or topics the call was for.
    """

    step: str
    problem: str
    items: list[str]
    detail: str = ""


class EvidenceLink(Strict):
    """An evidence statement that supports or contradicts one party statement of its topic.

    `votes` holds each labeling pass as "<party unit ID>:<label>" or "none:none".
    """

    id: str
    evidence: str
    party: str
    label: Literal["supports", "contradicts"]
    votes: list[str] = Field(default_factory=list)


class TopicRank(Strict):
    """The rank of a topic from one party's perspective.

    `tier` is 1 (most important) to 6. `position` is the place in the ranked list, from 1.
    `reason` says in a few words why the topic has its tier.
    """

    tier: int
    position: int
    reason: str
    documents: int


class Topic(Strict):
    """A group of units on one subject.

    The topic with ID `NO_TOPIC` holds the statements that fit no topic. It has no issue and
    its statements are not paired for relations.
    """

    id: str
    name: str
    units: list[str]
    no_topic: bool = False
    fallback_used: bool = False
    issue: int | None = None
    evidence: list[str] = Field(default_factory=list)
    linked: list[str] = Field(default_factory=list)
    rank: dict[str, TopicRank] = Field(default_factory=dict)
    role_card: list[str] = Field(default_factory=list)


class Relation(Strict):
    """A label for one checked pair of units."""

    id: str
    a: str
    b: str
    layer: Layer
    group: Group
    label: str
    flags: list[Flag] = Field(default_factory=list)

    @model_validator(mode="after")
    def label_fits(self) -> Relation:
        """Reject a label that is not allowed for the relation's layer and group."""
        if self.label not in allowed_labels(self.layer, self.group):
            raise ValueError(f"label '{self.label}' not allowed for {self.layer}/{self.group}")
        return self


class Assessed(Strict):
    """The partners a unit was checked against for one layer and group."""

    unit: str
    layer: Layer
    group: Group
    candidates: list[str]


class CaseMeta(Strict):
    """Run metadata stored in case.json."""

    id: str
    title: str
    run_type: Literal["preparation", "demo"]
    model: str
    models_answered: list[str]
    embedding_model: str
    prompt_versions: dict[str, str]
    config_hash: str
    created: str


class Case(Strict):
    """The whole case.json that the interface reads."""

    case: CaseMeta
    parties: dict[str, str]
    actors: dict[str, Actor]
    documents: list[Document]
    paragraphs: list[Paragraph]
    segments: list[Segment]
    units: list[Unit]
    topics: list[Topic]
    relations: list[Relation]
    assessed: list[Assessed]
    links: list[Link] = Field(default_factory=list)
    background: list[str] = Field(default_factory=list)
    selection: dict = Field(default_factory=dict)
    evidence_links: list[EvidenceLink] = Field(default_factory=list)
    problems: list[Problem] = Field(default_factory=list)

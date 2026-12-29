export const LAYERS = [
  { key: "fact", name: "Facts", type: "Factual claim" },
  { key: "norm", name: "Norms", type: "Norm" },
  { key: "position", name: "Positions", type: "Position" },
];

const SEMANTIC = new Set([
  "same_claim", "contradicts", "converges", "diverges",
  "compatible", "conflicts", "different_preferences",
]);

export const TONE = {
  same_claim: "agree", converges: "agree", compatible: "agree",
  contradicts: "conflict", diverges: "conflict", conflicts: "conflict",
  different_preferences: "differ",
};

export const LABEL_TEXT = {
  same_claim: "same claim", contradicts: "contradicts", converges: "converges",
  diverges: "diverges", compatible: "compatible", conflicts: "conflicts",
  different_preferences: "different preferences", no_relation: "no relation",
  unclear: "undecided",
};

export const UNCLEAR = "unclear";
export const ALL = "all";

export const TIER_NAMES = {
  1: "Conflict between positions",
  2: "We have a position, they do not",
  3: "They have a position, we do not",
  4: "Facts or norms disputed",
  5: "Both have positions, no conflict",
  6: "No position from either party",
};

/** The perspective from the URL, "A" unless `as=B`. */
export const perspectiveFromUrl = () => (new URLSearchParams(window.location.search).get("as") === "B" ? "B" : "A");
/** The tab name of a layer key, including the unclear tab for statements whose type or view is not settled. */
export const layerName = (key) => (key === UNCLEAR ? "Unclear" : key === ALL ? "All" : LAYERS.find((l) => l.key === key)?.name || key);
/** The statement type name of a layer key, such as "Factual claim". */
export const layerType = (key) => (key === ALL ? "Statement" : LAYERS.find((l) => l.key === key)?.type || key);

/** The types of a statement as short words, e.g. "fact + position". */
export const typeWords = (u) => ["position", "norm", "fact"].filter((t) => u.types.includes(t)).join(" + ");

/** Why a statement is unclear, in plain words. */
export function unclearReason(u) {
  const parts = [];
  if (u.type_status === "other") parts.push("not a fact, norm, or position");
  else if (u.type_status !== "ok") parts.push("type unclear");
  if (u.side == null || u.described_party === "unclear") parts.push("whose view is unclear");
  return parts.join(", ");
}

const SPEAKER_PREFIX = /^\s*[^:\n]{1,20}:\s+/;
const REFERS_BACK = /^(This|These|That|Those|It|Its|Such|However|Therefore|Thus|Nevertheless|Moreover|Additionally|In addition|The situation|This situation)\b/;
/** The statement text without a speaker prefix such as "Host: ", which the actor hub already shows. */
export const displayText = (u) => (u.speaker_method === "code" ? u.text.replace(SPEAKER_PREFIX, "") : u.text);

export const SKIP_TEXT = {
  greeting_or_procedure: "greeting or procedure",
  narrative_no_claim: "narrative without a claim",
  heading_only: "heading only",
  backchannel: "short reply to the previous speaker",
  other: "other",
};

/** The case id from the `case` URL parameter. */
export function caseIdFromUrl() {
  const id = new URLSearchParams(window.location.search).get("case");
  return id || "sim1";
}

async function getJson(url, options) {
  const res = await fetch(url, options);
  if (!res.ok) {
    let detail = "";
    try {
      detail = (await res.json()).detail || "";
    } catch {
      detail = res.statusText;
    }
    throw new Error(`${res.status} ${detail}`);
  }
  return res.json();
}

/** Fetches the processed case (backend contract: backend/tg/schema.py, class Case). */
export const fetchCase = (id) => getJson(`/api/case/${encodeURIComponent(id)}`);
/** Fetches the relations the user rejected. */
export const fetchRejections = (id) => getJson(`/api/rejections/${encodeURIComponent(id)}`);
/** Removes the user's rejection of one relation. */
export const deleteRejection = (id, relationId) =>
  getJson(`/api/rejections/${encodeURIComponent(id)}/${encodeURIComponent(relationId)}`, { method: "DELETE" });
/** Fetches the user's corrections to statements. */
export const fetchCorrections = (id) => getJson(`/api/corrections/${encodeURIComponent(id)}`);
/** Saves a correction of one field of one statement. */
export const postCorrection = (id, unitId, field, value) =>
  getJson(`/api/corrections/${encodeURIComponent(id)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ unit_id: unitId, field, value }),
  });
/** Removes the correction of one field of one statement. */
export const deleteCorrection = (id, unitId, field) =>
  getJson(`/api/corrections/${encodeURIComponent(id)}/${encodeURIComponent(unitId)}/${field}`, { method: "DELETE" });

/** Applies the user's corrections on top of the pipeline output, keeping the pipeline values in each statement's `corrected` map and leaving relations as they are until a rerun. */
export function applyCorrections(data, corrections) {
  const live = (Array.isArray(corrections) ? corrections : []).filter((c) => c.applies_to);
  if (!live.length) return data;
  const units = data.units.map((u) => ({ ...u }));
  const byId = new Map(units.map((u) => [u.id, u]));
  const topics = data.topics.map((t) => ({ ...t, units: [...t.units] }));
  const topicByName = new Map(topics.map((t) => [t.name, t]));
  const sideOf = (actor) => (actor === data.parties.A ? "A" : actor === data.parties.B ? "B" : data.actors[actor]?.side || null);
  for (const c of live) {
    const u = byId.get(c.applies_to);
    if (!u) continue;
    u.corrected = { ...(u.corrected || {}) };
    if (c.field === "types") {
      u.corrected.types = { types: u.types, type_status: u.type_status };
      u.types = c.value;
      u.type_status = "ok";
    } else if (c.field === "described_party") {
      u.corrected.described_party = u.described_party;
      u.described_party = c.value;
      u.side = sideOf(c.value);
    } else if (c.field === "topic_name") {
      const to = topicByName.get(c.value);
      const from = topics.find((t) => t.id === u.topic);
      if (!to || to === from) continue;
      u.corrected.topic_name = from?.name;
      if (from) from.units = from.units.filter((id) => id !== u.id);
      to.units.push(u.id);
      u.topic = to.id;
    }
  }
  return { ...data, units, topics };
}

/** The document file name without its number prefix and underscores, so "04_Podcast_on_Beta" becomes "Podcast on Beta". */
export const cleanDocName = (name) => name.replace(/^\d+_/, "").replaceAll("_", " ");

/** Fetches the keys of the open questions marked as checked. */
export const fetchChecks = (id) => getJson(`/api/checks/${encodeURIComponent(id)}`);
/** Marks an open question as checked or unchecked. */
export const postCheck = (id, key, checked) =>
  getJson(`/api/checks/${encodeURIComponent(id)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ key, checked }),
  });

/** A key for a passage from its document, offsets and length, which survives reruns that renumber units. */
export const passageKey = (p) => `${p.doc}:${p.start}:${p.end}:${(p.text || "").length}`;

/** Fetches the user's notes. */
export const fetchNotes = (id) => getJson(`/api/notes/${encodeURIComponent(id)}`);
/** Saves the user's note under a key. */
export const postNote = (id, key, text) =>
  getJson(`/api/notes/${encodeURIComponent(id)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ key, text }),
  });
/** The note key of a statement. */
export const unitNoteKey = (u) => `unit|${passageKey(u)}`;

/** Rejects one relation. */
export const postRejection = (id, relationId) =>
  getJson(`/api/rejections/${encodeURIComponent(id)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ relation_id: relationId }),
  });

/** Whether a statement goes to review instead of a layer, because its type is not settled or the text does not establish whose view it is. */
export function isReview(u) {
  return u.type_status !== "ok" || u.side == null;
}

export const GROUP_NAME = { I: "Involved actors", M: "Media and reports" };
/** The display group of an actor: A or B for the parties and their sides, M for media, and I for other involved actors. */
export function actorGroup(data, actorId) {
  if (actorId === data.parties.A) return "A";
  if (actorId === data.parties.B) return "B";
  const a = data.actors[actorId];
  if (!a) return "I";
  if (a.side === "A" || a.side === "B") return a.side;
  return a.kind === "media" ? "M" : "I";
}

/** Every actor that a statement is attributed to, with "unclear" for statements whose view is unclear, ordered by group and count. */
export function actorChoices(data) {
  const counts = new Map();
  for (const u of data.units) counts.set(u.described_party, (counts.get(u.described_party) || 0) + 1);
  return [...counts.entries()]
    .map(([id, n]) => ({ id, n, group: id === UNCLEAR ? "U" : actorGroup(data, id) }))
    .sort((a, b) => "ABIMU".indexOf(a.group) - "ABIMU".indexOf(b.group) || b.n - a.n);
}

/** The actor ids of the party filter in the `parties` URL parameter, or null to show every actor. */
export function partiesFromUrl() {
  const raw = new URLSearchParams(window.location.search).get("parties");
  return raw ? raw.split(",").filter(Boolean).sort() : null;
}

/** The case data with only the statements of the chosen actors, and only the relations and checks between them; null shows everything. */
export function filterParties(data, parties) {
  if (!parties) return data;
  const shown = new Set(parties.filter((id) => data.units.some((u) => u.described_party === id)));
  if (!shown.size) return data;
  const units = data.units.filter((u) => shown.has(u.described_party));
  const kept = new Set(units.map((u) => u.id));
  return {
    ...data,
    partyFilter: shown,
    units,
    topics: data.topics.map((t) => ({ ...t, units: t.units.filter((id) => kept.has(id)) })).filter((t) => t.units.length),
    relations: data.relations.filter((r) => kept.has(r.a) && kept.has(r.b)),
    assessed: data.assessed.filter((a) => kept.has(a.unit)).map((a) => ({ ...a, candidates: a.candidates.filter((id) => kept.has(id)) })),
  };
}

/** Whether the party filter hides an actor's statements. */
export const isHidden = (data, actorId) => !!data.partyFilter && !data.partyFilter.has(actorId);

/** Derives the lookups and helpers the components need from the case data. */
export function buildModel(data) {
  const unitById = new Map(data.units.map((u) => [u.id, u]));
  const docById = new Map(data.documents.map((d) => [d.id, d]));
  const topicById = new Map(data.topics.map((t) => [t.id, t]));
  const topics = data.topics.filter((t) => !t.no_topic);
  const noTopic = data.topics.find((t) => t.no_topic) || null;
  const segmentsByDoc = new Map();
  for (const s of data.segments) {
    if (!segmentsByDoc.has(s.doc)) segmentsByDoc.set(s.doc, []);
    segmentsByDoc.get(s.doc).push(s);
  }

  const relsByUnit = new Map();
  for (const r of data.relations) {
    for (const id of [r.a, r.b]) {
      if (!relsByUnit.has(id)) relsByUnit.set(id, []);
      relsByUnit.get(id).push(r);
    }
  }
  const assessed = new Map(
    data.assessed.map((a) => [`${a.unit}|${a.layer}|${a.group}`, a.candidates]),
  );
  const duplicates = new Map();
  for (const u of data.units) {
    if (u.duplicate_of) {
      if (!duplicates.has(u.duplicate_of)) duplicates.set(u.duplicate_of, []);
      duplicates.get(u.duplicate_of).push(u.id);
    }
  }

  const actorName = (id) => {
    if (id === "other_actor") return "Unnamed actor";
    if (id === "unclear" || id == null) return "Unclear";
    return data.actors[id]?.name || id;
  };
  const groupOf = (u) => (isReview(u) ? null : actorGroup(data, u.described_party));

  const authorName = (id) => (id === "other_actor" ? "Not stated in the document" : actorName(id));

  const loc = (u) => {
    const doc = docById.get(u.doc);
    const name = cleanDocName(doc.name);
    if (u.page != null) return `${name}, p. ${u.page}`;
    const para = data.paragraphs.find((p) => p.id === u.paragraph);
    return `${name}, para. ${para ? para.index : "?"}`;
  };

  const around = (u, chars = 220) => {
    const text = docById.get(u.doc).text;
    const before = text.slice(Math.max(0, u.start - chars), u.start);
    const after = text.slice(u.end, u.end + chars);
    return {
      before: (u.start - chars > 0 ? "…" : "") + before,
      after: after + (u.end + chars < text.length ? "…" : ""),
    };
  };

  const inLayer = (ids, layer) => ids
    .map((id) => unitById.get(id))
    .filter((u) => u && !isReview(u) && (layer === ALL || u.types.includes(layer)));
  const layerUnits = (topicId, layer, withLinked = false) =>
    layer === UNCLEAR
      ? reviewUnits(topicId).map((u) => {
        const g = u.side == null || u.described_party === "unclear" ? "U" : actorGroup(data, u.described_party);
        return { key: `${u.id}@${layer}`, unit: u, layer, group: g };
      })
      : [
        ...inLayer(topicById.get(topicId).units, layer).map((u) => ({ key: `${u.id}@${layer}`, unit: u, layer, group: groupOf(u) })),
        ...(withLinked ? ghostsIn(topicId, layer) : [])
          .map((u) => ({ key: `${u.id}@${layer}`, unit: u, layer, group: groupOf(u), linked: true })),
      ];

  function ghostsIn(topicId, layer) {
    const own = new Set(inLayer(topicById.get(topicId).units, layer).map((u) => u.id));
    return inLayer(topicById.get(topicId).linked || [], layer).filter((u) =>
      relationsOf(u.id, layer, "cross_party").some((r) => SEMANTIC.has(r.label) && own.has(partnerOf(r, u.id))));
  }

  function reviewUnits(topicId) {
    return topicById
      .get(topicId)
      .units.map((id) => unitById.get(id))
      .filter((u) => u && isReview(u));
  }
  const homeLayer = (u) => (isReview(u) ? UNCLEAR : u.types.includes("position") ? "position" : ALL);

  const actorList = actorChoices(data).filter((a) => a.id !== UNCLEAR);

  const relationsOf = (unitId, layer, group) =>
    (relsByUnit.get(unitId) || []).filter((r) => (layer === ALL || r.layer === layer) && (!group || r.group === group));

  const partnerOf = (r, unitId) => (r.a === unitId ? r.b : r.a);

  const ATTRIBUTION_FLAGS = new Set(["ambiguous_attribution", "uncertain_type"]);
  const attributionFlags = (topicId) =>
    topicById
      .get(topicId)
      .units.filter((id) => (unitById.get(id)?.flags || []).some((f) => ATTRIBUTION_FLAGS.has(f.kind))).length;

  const mix = (topicId) => {
    const m = { A: 0, B: 0, I: 0, M: 0, S: 0, review: 0 };
    for (const id of topicById.get(topicId).units) {
      const u = unitById.get(id);
      if (!u) continue;
      if (isReview(u)) m.review += 1;
      else m[groupOf(u)] += 1;
    }
    m.S = m.I + m.M;
    return m;
  };

  const unitsByParagraph = new Map();
  for (const u of data.units) {
    if (!unitsByParagraph.has(u.paragraph)) unitsByParagraph.set(u.paragraph, []);
    unitsByParagraph.get(u.paragraph).push(u);
  }
  for (const list of unitsByParagraph.values()) list.sort((a, b) => a.start - b.start);
  const passageOf = (u) => unitsByParagraph.get(u.paragraph) || [u];
  const segById = new Map(data.segments.map((x) => [x.id, x]));
  const leadIn = (u) => {
    if (!REFERS_BACK.test(displayText(u))) return null;
    const first = segById.get(u.segments[0]);
    const doc = docById.get(u.doc);
    const prev = (segmentsByDoc.get(u.doc) || []).filter((x) => x.paragraph === u.paragraph && x.end <= first.start)
      .sort((a, b) => b.start - a.start)[0];
    return prev ? doc.text.slice(prev.start, prev.end) : null;
  };

  return {
    data,
    topics,
    noTopic,
    unitById,
    docById,
    passageOf,
    leadIn,
    topicById,
    segmentsByDoc,
    actorName,
    authorName,
    groupOf,
    loc,
    around,
    layerUnits,
    reviewUnits,
    homeLayer,
    actorList,
    relationsOf,
    partnerOf,
    attributionFlags,
    openQuestions: () => openQuestions(data, unitById),
    topicNoteKey: (topicId) => {
      const t = topicById.get(topicId);
      return `topic|${t.name}|${t.units.map((id) => unitById.get(id)).filter(Boolean).map(passageKey).sort()[0] || ""}`;
    },
    docCount: (units) => new Set(units.map((u) => u.doc)).size,
    mix,
    duplicatesOf: (id) => duplicates.get(id) || [],
    assessedOf: (unitId, layer, group) => (layer === ALL
      ? [...new Set(LAYERS.flatMap((l) => assessed.get(`${unitId}|${l.key}|${group}`) || []))]
      : assessed.get(`${unitId}|${layer}|${group}`) || []),
  };
}

/** Everything the tool is unsure about or cannot see, as one list of items with stable keys, where a gap means no party statement in the documents, not a silent party, and gaps are left out while the party filter hides a party. */
export function openQuestions(data, unitById) {
  const out = [];
  const P = data.parties;
  const bothShown = !isHidden(data, P.A) && !isHidden(data, P.B);
  for (const t of data.topics) {
    if (t.no_topic || !bothShown) continue;
    const us = t.units.map((id) => unitById.get(id)).filter(Boolean);
    const anchor = us.map(passageKey).sort()[0] || "";
    for (const l of LAYERS) {
      const inL = us.filter((u) => !isReview(u) && u.types.includes(l.key));
      const a = inL.filter((u) => u.described_party === P.A).length;
      const b = inL.filter((u) => u.described_party === P.B).length;
      for (const [side, n, other] of [["B", b, a], ["A", a, b]]) {
        if (n === 0 && other > 0) {
          out.push({ kind: "gap", key: `gap|${t.name}|${anchor}|${l.key}|${side}`, topic: t.id, layer: l.key, side, other });
        }
      }
    }
  }
  for (const r of data.relations) {
    if (r.group !== "cross_party" || r.label !== "unclear") continue;
    const a = unitById.get(r.a), b = unitById.get(r.b);
    if (!a || !b) continue;
    out.push({ kind: "undecided", key: `und|${passageKey(a)}|${passageKey(b)}|${r.layer}`, a, b, layer: r.layer, topic: a.topic });
  }
  for (const u of data.units) {
    if (!u.topic) continue;
    if (isReview(u)) out.push({ kind: "unclear", key: `unc|${passageKey(u)}`, u, topic: u.topic });
    if (u.flags.some((f) => f.kind === "ambiguous_attribution")) out.push({ kind: "attribution", key: `attr|${passageKey(u)}`, u, topic: u.topic });
    if (u.flags.some((f) => f.kind === "uncertain_topic")) out.push({ kind: "fit", key: `fit|${passageKey(u)}`, u, topic: u.topic });
  }
  for (const s of data.segments) {
    if (s.extraction !== "skipped" || !s.possibly_missed) continue;
    const doc = data.documents.find((d) => d.id === s.doc);
    out.push({ kind: "missed", key: `miss|${passageKey({ ...s, text: doc.text.slice(s.start, s.end) })}`, s, text: doc.text.slice(s.start, s.end) });
  }
  return out;
}

/** The cross-party relation counts of a party statement in one layer as text, or null for a statement that is not a party's. */
export function relationSummary(model, u, layer) {
  if (u.side !== "A" && u.side !== "B") return null;
  const s = crossPartyStatus(model, u.id, layer);
  const parts = [];
  if (s.drawn.length) parts.push(`${s.drawn.length} relation${s.drawn.length > 1 ? "s" : ""}`);
  if (s.undecided.length) parts.push(`${s.undecided.length} undecided`);
  if (s.kind === "none_identified") parts.push("no relation identified");
  if (s.kind === "not_checked") parts.push("not checked");
  return parts.join(", ");
}

/** The cross-party relations of a statement in one layer, which count as none identified only when every checked candidate is no_relation. */
export function crossPartyStatus(model, unitId, layer) {
  const checked = model.assessedOf(unitId, layer, "cross_party");
  if (checked.length === 0) return { kind: "not_checked", checked: 0, drawn: [], undecided: [] };
  const rels = model.relationsOf(unitId, layer, "cross_party");
  const drawn = rels.filter((r) => SEMANTIC.has(r.label));
  const undecided = rels.filter((r) => r.label === "unclear");
  const allNone = rels.length > 0 && rels.every((r) => r.label === "no_relation");
  return { kind: allNone ? "none_identified" : "has", checked: checked.length, drawn, undecided };
}

/** Whether a relation label is a semantic relation that is drawn as a line. */
export function isSemantic(label) {
  return SEMANTIC.has(label);
}

const enc = encodeURIComponent;
const postJson = (url, body) =>
  getJson(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) });
/** Fetches the list of cases. */
export const fetchCases = () => getJson("/api/cases");
/** Creates a new case with a title. */
export const createCase = (title) => postJson("/api/cases", { title });
/** Fetches the setup of a case. */
export const fetchIntake = (id) => getJson(`/api/intake/${enc(id)}`);
/** Saves parts of the setup of a case. */
export const saveIntake = (id, parts) => postJson(`/api/intake/${enc(id)}`, parts);
/** Uploads one file of a case as a raw request body. */
export const uploadFile = (id, path, file) =>
  getJson(`/api/intake/${enc(id)}/files?path=${enc(path)}`, { method: "PUT", body: file });
/** Removes one uploaded file of a case. */
export const removeFile = (id, path) => getJson(`/api/intake/${enc(id)}/files?path=${enc(path)}`, { method: "DELETE" });
/** Asks the backend to suggest the actors of a case. */
export const suggestActors = (id) => postJson(`/api/intake/${enc(id)}/suggest`);
/** Starts the pipeline run of a case. */
export const startRun = (id) => postJson(`/api/intake/${enc(id)}/run`);
/** Fetches the pipeline status of a case. */
export const fetchStatus = (id) => getJson(`/api/intake/${enc(id)}/status`);
/** Fetches the API budget. */
export const fetchBudget = () => getJson("/api/budget");

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ALL, UNCLEAR, applyCorrections, buildModel, caseIdFromUrl, crossPartyStatus, deleteCorrection, deleteRejection,
  filterParties, partiesFromUrl, perspectiveFromUrl, fetchCase, fetchChecks, fetchCorrections, fetchNotes, fetchRejections, postCheck, postCorrection, postNote, postRejection,
} from "./api.js";
import ActorProfile from "./ActorProfile.jsx";
import CaseGrid from "./CaseGrid.jsx";
import CaseOverview from "./CaseOverview.jsx";
import OpenQuestions from "./OpenQuestions.jsx";
import RankingView from "./RankingView.jsx";
import DocumentView from "./DocumentView.jsx";
import Inspector from "./SourcePanel.jsx";
import Sidebar from "./Sidebar.jsx";
import TopicBoard from "./TopicBoard.jsx";

function bestLayer(model, topicId) {
  if (model.layerUnits(topicId, "position").length) return "position";
  return model.layerUnits(topicId, ALL).length || !model.reviewUnits(topicId).length ? ALL : UNCLEAR;
}

function viewFromUrl(model) {
  const p = new URLSearchParams(window.location.search);
  const topicId = p.get("topic");
  if (topicId && model.topicById.has(topicId)) {
    const layer = p.get("layer") || bestLayer(model, topicId);
    const unitId = p.get("unit");
    const selection = unitId && model.unitById.has(unitId) ? { unitId, layer } : null;
    const m = p.get("mode");
    return { name: "topic", topicId, layer, selection, mode: m === "board" ? "board" : "graph", hub: selection ? null : p.get("hub") };
  }
  const actor = p.get("actor");
  if (actor && model.data.actors[actor]) return { name: "overview", actor };
  const profile = p.get("profile");
  if (profile && model.data.actors[profile]) return { name: "profile", actor: profile };
  if (p.get("view") === "grid") return { name: "grid" };
  if (p.get("view") === "ranking") return { name: "ranking" };
  if (p.get("view") === "questions") return { name: "questions", qTopic: p.get("qtopic"), qParty: p.get("qparty") };
  const docId = p.get("doc");
  if (docId && model.docById.has(docId)) {
    const start = p.get("start"), end = p.get("end");
    return { name: "document", docId, focus: start ? { start: +start, end: +end } : null };
  }
  return { name: "overview" };
}

function urlFromView(caseId, v, parties, us) {
  const p = new URLSearchParams({ case: caseId });
  if (parties) p.set("parties", parties.join(","));
  if (us === "B") p.set("as", "B");
  if (v.name === "topic") {
    p.set("topic", v.topicId);
    p.set("layer", v.layer);
    if (v.mode !== "graph") p.set("mode", v.mode);
    if (v.selection) p.set("unit", v.selection.unitId);
    else if (v.hub) p.set("hub", v.hub);
  } else if (v.name === "overview") {
    if (v.actor) p.set("actor", v.actor);
  } else if (v.name === "grid") {
    p.set("view", "grid");
  } else if (v.name === "ranking") {
    p.set("view", "ranking");
  } else if (v.name === "profile") {
    p.set("profile", v.actor);
  } else if (v.name === "questions") {
    p.set("view", "questions");
    if (v.qTopic) p.set("qtopic", v.qTopic);
    if (v.qParty) p.set("qparty", v.qParty);
  } else if (v.name === "document") {
    p.set("doc", v.docId);
    if (v.focus) {
      p.set("start", v.focus.start);
      p.set("end", v.focus.end);
    }
  }
  return `?${p.toString()}`;
}

const WIDE = new Set(["overview", "grid", "questions", "profile", "ranking"]);

function ViewSwitch({ current, onView, ranked }) {
  const views = [["overview", "Map"], ...(ranked ? [["ranking", "Ranking"]] : []), ["grid", "Grid"], ["questions", "Open questions"]];
  return (
    <div className="segmented view-switch" role="tablist" aria-label="Case view">
      {views.map(([key, label]) => (
        <button key={key} type="button" role="tab" aria-selected={current === key} className={current === key ? "on" : ""} onClick={() => onView(key)}>
          {label}
        </button>
      ))}
    </div>
  );
}

/** The app shell with navigation, the main view and the inspector, with the view kept in the URL. */
export default function App() {
  const caseId = caseIdFromUrl();
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [rejections, setRejections] = useState([]);
  const [rejectError, setRejectError] = useState(null);
  const [view, setView] = useState({ name: "overview" });
  const [navOpen, setNavOpen] = useState(false);
  const [docTopic, setDocTopic] = useState(null);
  const [sideTopic, setSideTopic] = useState(null);
  const [inspOpen, setInspOpen] = useState(() => typeof window === "undefined" || window.innerWidth >= 1300);
  const fromHistory = useRef(false);
  const [parties, setPartiesState] = useState(partiesFromUrl);
  const [us, setUs] = useState(perspectiveFromUrl);
  const setParties = useCallback((next) => {
    const sorted = next ? [...next].sort() : null;
    setPartiesState((prev) => ((prev || []).join() === (sorted || []).join() && !prev === !sorted ? prev : sorted));
  }, []);

  useEffect(() => {
    let live = true;
    Promise.all([fetchCase(caseId), fetchRejections(caseId).catch(() => []), fetchCorrections(caseId).catch(() => []), fetchChecks(caseId).catch(() => []),
      fetchNotes(caseId).catch(() => ({}))])
      .then(([c, r, k, ch, nt]) => {
        if (!live) return;
        setData(c);
        setRejections(r);
        setCorrections(k);
        setChecks(Array.isArray(ch) ? ch : []);
        setNotes(nt && !Array.isArray(nt) && !nt.units ? nt : {});
      })
      .catch((e) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [caseId]);

  const [corrections, setCorrections] = useState([]);
  const [checks, setChecks] = useState([]);
  const [notes, setNotes] = useState({});
  const [noteError, setNoteError] = useState(null);
  const corrected = useMemo(() => (data ? applyCorrections(data, corrections) : null), [data, corrections]);
  const model = useMemo(() => (corrected ? buildModel(filterParties(corrected, parties)) : null), [corrected, parties]);
  const rejectedIds = useMemo(() => new Set(rejections.map((r) => r.applies_to).filter(Boolean)), [rejections]);
  const staleRejections = useMemo(() => rejections.filter((r) => !r.applies_to), [rejections]);

  useEffect(() => {
    if (!model) return undefined;
    fromHistory.current = true;
    setView(viewFromUrl(model));
    const onPop = () => {
      fromHistory.current = true;
      setParties(partiesFromUrl());
      setUs(perspectiveFromUrl());
      setView(viewFromUrl(model));
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, [model, setParties]);
  useEffect(() => {
    if (!model) return;
    const url = urlFromView(caseId, view, parties, us);
    if (fromHistory.current) {
      fromHistory.current = false;
      if (url !== window.location.search) window.history.replaceState(null, "", url);
      return;
    }
    if (url !== window.location.search) window.history.pushState(null, "", url);
  }, [view, model, caseId, parties, us]);

  const showActor = useCallback((actor) => setView((v) => ({ name: "overview", actor: v.actor === actor ? undefined : actor })), []);
  const goOverview = useCallback(
    (circle) => setView((v) => ({
      name: "overview", from: v.name === "topic" ? { topicId: v.topicId, circle: circle?.cx != null ? circle : null } : undefined,
    })),
    [],
  );
  const openTopic = useCallback(
    (topicId, selection = null, enter = null, opts = {}) =>
      setView((v) => ({
        name: "topic", topicId, layer: selection?.layer || opts.layer || bestLayer(model, topicId), selection,
        mode: v.name === "topic" ? v.mode : "graph", enter, hub: selection ? null : opts.hub || null,
      })),
    [model],
  );
  const openProfile = useCallback((actor) => setView({ name: "profile", actor }), []);
  const showView = useCallback((name) => setView({ name }), []);
  const showQuestions = useCallback((filter = {}) => setView({ name: "questions", qTopic: filter.topic || null, qParty: filter.party || null }), []);
  const openDocument = useCallback((docId, focus) => setView({ name: "document", docId, focus }), []);
  const openUnit = useCallback(
    (u) => (u.topic ? openTopic(u.topic, { unitId: u.id, layer: model.homeLayer(u) }) : openDocument(u.doc, { start: u.start, end: u.end })),
    [openTopic, openDocument, model],
  );
  const select = useCallback((selection) => setView((v) => ({
    ...v, selection, layer: selection?.layer || v.layer, enter: null,
    hub: selection ? null : v.backHub ?? v.hub,
    backHub: selection ? v.hub ?? v.backHub ?? null : null,
  })), []);
  const setHub = useCallback((hub) => setView((v) => ({ ...v, hub, backHub: null, selection: hub ? null : v.selection, enter: null })), []);
  const setMode = useCallback((mode) => setView((v) => ({ ...v, mode, enter: null })), []);
  const setLayer = useCallback(
    (layer) => setView((v) => ({ ...v, layer, selection: v.selection?.layer === layer ? v.selection : null, enter: null })),
    [],
  );

  useEffect(() => {
    if (view.selection) setInspOpen(true);
  }, [view.selection]);

  useEffect(() => {
    if (!model) return;
    setView((v) => {
      if (v.name !== "topic" || !v.selection) return v;
      const u = model.unitById.get(v.selection.unitId);
      if (!u) return v;
      const home = model.homeLayer(u);
      const inLayer = u.topic === v.topicId && (home === UNCLEAR ? v.layer === UNCLEAR : u.types.includes(v.layer));
      if (inLayer) return v;
      return { ...v, topicId: u.topic, layer: home, selection: { unitId: u.id, layer: home }, enter: null };
    });
  }, [model]);

  useEffect(() => setNavOpen(false), [view]);

  useEffect(() => {
    const onKey = (e) => {
      if (e.key !== "Escape" || e.target.closest?.("input, textarea")) return;
      setView((v) => (v.selection ? { ...v, selection: null } : v.name !== "overview" ? { name: "overview" } : v));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const reject = useCallback(async (relationId) => {
    setRejectError(null);
    try {
      const saved = await postRejection(caseId, relationId);
      setRejections((rs) => [...rs, saved]);
    } catch (e) {
      setRejectError(e.message);
    }
  }, [caseId]);
  const saveNote = useCallback(async (key, text) => {
    setNoteError(null);
    try {
      setNotes(await postNote(caseId, key, text));
    } catch (e) {
      setNoteError(e.message);
    }
  }, [caseId]);
  const check = useCallback(async (key, checked) => {
    setChecks((ks) => (checked ? [...ks, key] : ks.filter((k) => k !== key)));
    try {
      setChecks(await postCheck(caseId, key, checked));
    } catch {
      setChecks(await fetchChecks(caseId).catch(() => []));
    }
  }, [caseId]);
  const unreject = useCallback(async (relationId) => {
    setRejectError(null);
    try {
      await deleteRejection(caseId, relationId);
      setRejections((rs) => rs.filter((r) => r.applies_to !== relationId));
    } catch (e) {
      setRejectError(e.message);
    }
  }, [caseId]);
  const [correctError, setCorrectError] = useState(null);
  const correct = useCallback(async (unitId, field, value) => {
    setCorrectError(null);
    try {
      if (value == null) {
        await deleteCorrection(caseId, unitId, field);
      } else {
        await postCorrection(caseId, unitId, field, value);
      }
      setCorrections(await fetchCorrections(caseId));
    } catch (e) {
      setCorrectError(e.message);
    }
  }, [caseId]);

  if (error) return <main className="center-msg"><p className="error">Could not load case “{caseId}”: {error}</p></main>;
  if (!model) return <main className="center-msg"><p className="muted">Loading…</p></main>;

  return (
    <div className={`shell ${WIDE.has(view.name) ? "no-inspector" : ""} ${inspOpen ? "" : "insp-folded"}`}>
      <button type="button" className="nav-toggle" aria-expanded={navOpen} onClick={() => setNavOpen((o) => !o)}>
        ☰ Topics
      </button>
      <Sidebar
        model={model}
        caseData={corrected}
        parties={parties}
        onParties={setParties}
        view={view}
        open={navOpen}
        onOverview={goOverview}
        onOpenTopic={openTopic}
        onOpenUnit={openUnit}
        onProfile={openProfile}
        onHoverTopic={setSideTopic}
        us={us}
        onUs={setUs}
      />

      <main className="main">
        {(view.name === "overview" || view.name === "grid" || view.name === "questions" || view.name === "profile" || view.name === "ranking") && (
          <ViewSwitch current={view.name} onView={showView} ranked={!!corrected?.selection?.chosen} />
        )}
        {view.name === "ranking" && (
          <div className="page-wrap"><RankingView caseData={corrected} onOpenUnit={openDocument} us={us} onUs={setUs} /></div>
        )}
        {view.name === "grid" && (
          <div className="page-wrap"><CaseGrid model={model} onOpenTopic={openTopic} onProfile={openProfile} /></div>
        )}
        {view.name === "questions" && (
          <div className="page-wrap">
            <OpenQuestions model={model} checks={checks} onCheck={check} onOpenTopic={openTopic} onOpenDocument={openDocument}
              topic={view.qTopic} party={view.qParty} onFilter={showQuestions} />
          </div>
        )}
        {view.name === "profile" && (
          <div className="page-wrap">
            <ActorProfile model={model} actor={view.actor} onOpenTopic={openTopic} onOpenDocument={openDocument} onBack={() => window.history.back()} />
          </div>
        )}
        {view.name === "overview" && (
          <div className="canvas-wrap full">
            <CaseOverview onProfile={openProfile} model={model} from={view.from} actor={view.actor} hoverTopic={sideTopic} onActor={showActor} staleRejections={staleRejections} onOpenTopic={openTopic} onOpenDocument={openDocument} us={us} />
          </div>
        )}
        {view.name === "topic" && (
          <TopicBoard
            model={model}
            topicId={view.topicId}
            layer={view.layer}
            onLayer={setLayer}
            mode={view.mode}
            onMode={setMode}
            selection={view.selection}
            rejectedIds={rejectedIds}
            onSelect={select}
            onOverview={goOverview}
            enter={view.enter}
            hub={view.hub}
            onHub={setHub}
            notes={notes}
            us={us}
            onOpenUnit={openUnit}
          />
        )}
        {view.name === "document" && (
          <div className="doc-wrap">
            <DocumentView
              model={model}
              docId={view.docId}
              focus={view.focus}
              hoverTopic={docTopic}
              onBack={() => window.history.back()}
              onOpenUnit={openUnit}
            />
          </div>
        )}
      </main>

      {!WIDE.has(view.name) && (
        <Inspector
          model={model}
          view={view}
          rejectedIds={rejectedIds}
          rejectError={rejectError}
          onReject={reject}
          onUnreject={unreject}
          onCorrect={correct}
          correctError={correctError}
          onSelect={select}
          onHub={setHub}
          onProfile={openProfile}
          onQuestions={showQuestions}
          checks={checks}
          notes={notes}
          onNote={saveNote}
          noteError={noteError}
          onOpenTopic={openTopic}
          onOpenDocument={openDocument}
          docTopic={docTopic}
          onDocTopic={setDocTopic}
          open={inspOpen}
          onToggle={() => setInspOpen((o) => !o)}
        />
      )}
    </div>
  );
}

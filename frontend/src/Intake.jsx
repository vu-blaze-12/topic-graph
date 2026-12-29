import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  cleanDocName, createCase, fetchBudget, fetchCases, fetchIntake, fetchStatus, removeFile, saveIntake, startRun,
  suggestActors, uploadFile,
} from "./api.js";
import BuildView from "./BuildView.jsx";

const ACCEPT = ".pdf,.docx,.txt,.md,.zip";
const KINDS = [["party", "Party"], ["involved", "Involved"], ["media", "Media or report"]];
const slugId = (name) => name.toLowerCase().normalize("NFKD").replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 32) || "actor";
const goTo = (params) => { window.location.search = new URLSearchParams(params).toString(); };

/** The start page without a case: the list of cases and a form to create one. */
export function CaseList() {
  const [cases, setCases] = useState(null);
  const [title, setTitle] = useState("");
  const [error, setError] = useState(null);
  useEffect(() => { fetchCases().then(setCases).catch((e) => setError(e.message)); }, []);
  const create = async (e) => {
    e.preventDefault();
    try {
      const c = await createCase(title);
      goTo({ intake: c.id });
    } catch (err) {
      setError(err.message);
    }
  };
  return (
    <main className="intake-page">
      <header className="intake-head"><h1>Topic Graph</h1><p className="muted">Negotiation preparation from case documents.</p></header>
      {error && <p className="error">{error}</p>}
      <section className="intake-card">
        <h2>Cases</h2>
        {!cases && !error && <p className="muted">Loading…</p>}
        {cases && cases.length === 0 && <p className="muted">No cases yet.</p>}
        <ul className="case-list">
          {(cases || []).map((c) => (
            <li key={c.id}>
              <a href={c.processed ? `?case=${c.id}` : `?intake=${c.id}`}>{c.title}</a>
              <span className="muted small">
                {c.running ? "processing…" : c.processed ? "ready" : "being set up"}
              </span>
              {c.intake && c.processed && <a className="small" href={`?intake=${c.id}`}>setup</a>}
            </li>
          ))}
        </ul>
      </section>
      <section className="intake-card">
        <h2>New case</h2>
        <form onSubmit={create} className="row-form">
          <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Name, for example: Camp negotiation" aria-label="Case name" />
          <button type="submit" className="primary" disabled={!title.trim()}>Create</button>
        </form>
      </section>
    </main>
  );
}

/** Sets up a new case: documents, actors and authors, then check and run. */
export default function Intake({ id }) {
  const [state, setState] = useState(null);
  const [error, setError] = useState(null);
  const [step, setStep] = useState("documents");
  const [showRun, setShowRun] = useState(false);

  const reload = useCallback(() => fetchIntake(id).then((s) => { setState(s); setError(null); return s; }).catch((e) => setError(e.message)), [id]);
  useEffect(() => {
    reload().then((s) => {
      if (!s) return;
      if (s.status?.state && s.status.state !== "idle") setShowRun(true);
      else if (s.files.length) setStep(Object.keys(s.actors).length ? "check" : "actors");
    });
  }, [reload]);

  const save = useCallback(async (parts) => {
    setState((s) => ({ ...s, ...parts }));
    try {
      setState(await saveIntake(id, parts));
    } catch (e) {
      setError(e.message);
    }
  }, [id]);

  if (!state) return <main className="intake-page">{error ? <p className="error">{error}</p> : <p className="muted">Loading…</p>}</main>;

  const steps = [["documents", `1 Documents (${state.files.length})`], ["actors", `2 Actors and authors (${Object.keys(state.actors).length})`], ["check", "3 Check and run"]];
  return (
    <main className="intake-page">
      <header className="intake-head">
        <a href="/" className="muted small">← All cases</a>
        <h1>
          <input className="title-input" defaultValue={state.title} aria-label="Case name"
            onBlur={(e) => e.target.value.trim() && e.target.value !== state.title && save({ title: e.target.value.trim() })} />
        </h1>
      </header>
      {error && <p className="error">{error}</p>}
      {showRun ? (
        <RunView id={id} onBack={() => { setShowRun(false); reload(); }} />
      ) : (
        <>
          <nav className="segmented intake-steps" role="tablist" aria-label="Setup steps">
            {steps.map(([k, label]) => (
              <button key={k} type="button" role="tab" aria-selected={step === k} className={step === k ? "on" : ""} onClick={() => setStep(k)}>{label}</button>
            ))}
          </nav>
          {step === "documents" && <DocumentsStep id={id} state={state} reload={reload} save={save} onNext={() => setStep("actors")} />}
          {step === "actors" && <ActorsStep id={id} state={state} save={save} setState={setState} onNext={() => setStep("check")} />}
          {step === "check" && <CheckStep id={id} state={state} onStarted={() => setShowRun(true)} onStep={setStep} />}
        </>
      )}
    </main>
  );
}

function DocumentsStep({ id, state, reload, save, onNext }) {
  const [busy, setBusy] = useState(null);
  const [report, setReport] = useState(null);
  const [drag, setDrag] = useState(false);
  const [open, setOpen] = useState(null);
  const input = useRef(null);
  const folderInput = useRef(null);

  const upload = async (files) => {
    const added = [], skipped = [], failed = [];
    let i = 0;
    for (const f of files) {
      i += 1;
      setBusy(`Uploading ${i} of ${files.length}: ${f.name}`);
      try {
        const out = await uploadFile(id, f.webkitRelativePath || f.name, f);
        added.push(...out.added);
        skipped.push(...out.skipped);
      } catch (e) {
        failed.push(`${f.name}: ${e.message}`);
      }
    }
    setBusy("Reading the documents…");
    await reload();
    setBusy(null);
    setReport({ added, skipped, failed });
  };

  const byFolder = useMemo(() => {
    const m = new Map();
    for (const f of state.files) {
      if (!m.has(f.folder)) m.set(f.folder, []);
      m.get(f.folder).push(f);
    }
    return [...m];
  }, [state.files]);
  const docState = (path) => state.documents[path] || {};
  const toggle = (path, include) => save({ documents: { ...state.documents, [path]: { ...docState(path), excluded: !include } } });

  return (
    <section className="intake-card">
      <div
        className={`drop-zone ${drag ? "on" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); upload([...e.dataTransfer.files]); }}
      >
        <p><strong>Drop documents here</strong>, or a .zip with folders.</p>
        <p className="muted small">PDF, Word (.docx), and text files. Folder names are kept, they help to tell whose material it is.</p>
        <div className="row-form">
          <button type="button" onClick={() => input.current.click()}>Choose files</button>
          <button type="button" onClick={() => folderInput.current.click()}>Choose a folder</button>
        </div>
        <input ref={input} type="file" multiple accept={ACCEPT} hidden onChange={(e) => { upload([...e.target.files]); e.target.value = ""; }} />
        <input ref={folderInput} type="file" multiple hidden webkitdirectory="" onChange={(e) => { upload([...e.target.files]); e.target.value = ""; }} />
      </div>
      {busy && <p className="busy"><span className="spinner" /> {busy}</p>}
      {report && !busy && (
        <p className="muted small">
          Added {report.added.length} document{report.added.length === 1 ? "" : "s"}.
          {report.skipped.length > 0 && ` Not taken (format not supported): ${report.skipped.join(", ")}.`}
          {report.failed.length > 0 && <span className="error"> Failed: {report.failed.join("; ")}</span>}
        </p>
      )}

      {state.files.length > 0 && (
        <>
          <p className="grid-summary">
            <span>{state.files.length} documents, {state.estimate.paragraphs} paragraphs</span>
            <span className="muted small">Untick a document to leave it out of the run. Click a name to see its first lines.</span>
          </p>
          {byFolder.map(([folder, files]) => (
            <div key={folder} className="doc-folder">
              <h3>{folder ? `📁 ${folder}` : "Top level"} <span className="count">{files.length}</span></h3>
              <table className="intake-table">
                <tbody>
                  {files.map((f) => (
                    <FileRow key={f.path} f={f} included={!docState(f.path).excluded} open={open === f.path}
                      onOpen={() => setOpen(open === f.path ? null : f.path)} onToggle={(v) => toggle(f.path, v)}
                      onRemove={async () => { await removeFile(id, f.path); reload(); }} />
                  ))}
                </tbody>
              </table>
            </div>
          ))}
          <div className="step-foot"><button type="button" className="primary" onClick={onNext}>Next: actors and authors →</button></div>
        </>
      )}
    </section>
  );
}

function FileRow({ f, included, open, onOpen, onToggle, onRemove }) {
  return (
    <>
      <tr className={included ? "" : "excluded"}>
        <td className="narrow"><input type="checkbox" aria-label={`Include ${f.name}`} checked={included} onChange={(e) => onToggle(e.target.checked)} /></td>
        <td><button type="button" className="linkish" onClick={onOpen}>{f.name}</button></td>
        <td className="muted small">{f.format}</td>
        <td className="muted small num">{f.error ? <span className="error">cannot be read</span> : `${f.paragraphs} paragraph${f.paragraphs === 1 ? "" : "s"}`}</td>
        <td className="small">{Object.keys(f.labels || {}).map((l) => <span key={l} className="chip">{l}:</span>)}</td>
        <td className="narrow"><button type="button" className="ghost" aria-label={`Remove ${f.name}`} title="Remove from the case" onClick={onRemove}>✕</button></td>
      </tr>
      {open && (
        <tr className="preview-row">
          <td />
          <td colSpan={5}>{f.error ? <p className="error">{f.error}</p> : <pre className="doc-preview">{f.preview}{f.chars > f.preview.length ? "\n…" : ""}</pre>}</td>
        </tr>
      )}
    </>
  );
}

function ActorsStep({ id, state, save, setState, onNext }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [newName, setNewName] = useState("");
  const actors = state.actors;
  const ids = Object.keys(actors);
  const included = state.files.filter((f) => !f.error && !(state.documents[f.path] || {}).excluded);

  const suggest = async () => {
    setBusy(true);
    setError(null);
    try {
      setState(await suggestActors(id));
    } catch (e) {
      setError(e.message);
    }
    setBusy(false);
  };
  const setActor = (aid, patch) => save({ actors: { ...actors, [aid]: { ...actors[aid], ...patch, suggested: false } } });
  const addActor = (e) => {
    e.preventDefault();
    let aid = slugId(newName);
    while (actors[aid]) aid += "_2";
    save({ actors: { ...actors, [aid]: { name: newName.trim(), kind: "involved" } } });
    setNewName("");
  };
  const removeActor = (aid) => {
    const { [aid]: _, ...rest } = actors;
    const parties = { ...state.parties };
    for (const k of ["A", "B"]) if (parties[k] === aid) parties[k] = null;
    const documents = Object.fromEntries(Object.entries(state.documents).map(([p, d]) => [p, {
      ...d, owner: d.owner === aid ? "other_actor" : d.owner,
      prefixes: Object.fromEntries(Object.entries(d.prefixes || {}).filter(([, v]) => v !== aid)),
    }]));
    save({ actors: rest, parties, documents });
  };
  const setParty = (side, aid) => {
    const parties = { ...state.parties, [side]: aid || null };
    const patch = { parties };
    if (aid && actors[aid]?.kind !== "party") patch.actors = { ...actors, [aid]: { ...actors[aid], kind: "party" } };
    save(patch);
  };
  const setDoc = (path, patch) => save({ documents: { ...state.documents, [path]: { ...(state.documents[path] || {}), ...patch } } });
  const options = (
    <>
      <option value="other_actor">Not stated</option>
      {ids.map((a) => <option key={a} value={a}>{actors[a].name}</option>)}
    </>
  );

  return (
    <section className="intake-card">
      <div className="suggest-bar">
        <button type="button" onClick={suggest} disabled={busy}>{busy ? <><span className="spinner" /> Reading the first lines…</> : "Suggest from the documents"}</button>
        <span className="muted small">One model call on file names, folders, and first lines. It fills empty fields only. Check every suggestion.</span>
      </div>
      {error && <p className="error">{error}</p>}

      <h3>Negotiating parties</h3>
      <p className="muted small">The two sides whose facts, norms, and positions are compared. Everyone else is shown around them.</p>
      <div className="party-pick">
        {["A", "B"].map((side) => (
          <label key={side} className={`party-${side}`}>
            <span className="side-label">Side {side}</span>
            <select value={state.parties[side] || ""} onChange={(e) => setParty(side, e.target.value)}>
              <option value="">Choose…</option>
              {ids.map((a) => <option key={a} value={a} disabled={state.parties[side === "A" ? "B" : "A"] === a}>{actors[a].name}</option>)}
            </select>
          </label>
        ))}
      </div>

      <h3>Actors <span className="count">{ids.length}</span></h3>
      <table className="intake-table actors-table">
        <tbody>
          {ids.map((aid) => {
            const side = state.parties.A === aid ? "A" : state.parties.B === aid ? "B" : null;
            return (
              <tr key={aid}>
                <td>
                  <input defaultValue={actors[aid].name} aria-label="Actor name" key={actors[aid].name}
                    onBlur={(e) => e.target.value.trim() && e.target.value !== actors[aid].name && setActor(aid, { name: e.target.value.trim() })} />
                  {actors[aid].suggested && <span className="chip tone-unclear" title="Suggested by the model, not yet changed by you">suggested</span>}
                </td>
                <td>
                  {side ? <span className={`side-label party-${side}`}>Side {side}</span> : (
                    <select value={actors[aid].kind === "party" ? "involved" : actors[aid].kind} aria-label="Kind" onChange={(e) => setActor(aid, { kind: e.target.value })}>
                      {KINDS.filter(([k]) => k !== "party").map(([k, l]) => <option key={k} value={k}>{l}</option>)}
                    </select>
                  )}
                </td>
                <td className="muted small">{((n) => `${n} document${n === 1 ? "" : "s"}`)(included.filter((f) => (state.documents[f.path] || {}).owner === aid).length)}</td>
                <td className="narrow"><button type="button" className="ghost" aria-label={`Remove ${actors[aid].name}`} onClick={() => removeActor(aid)}>✕</button></td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <form onSubmit={addActor} className="row-form">
        <input value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="Add an actor" aria-label="New actor name" />
        <button type="submit" disabled={!newName.trim()}>Add</button>
      </form>

      <h3>Who wrote each document</h3>
      <p className="muted small">
        The author is whose view the document gives. Choose "Not stated" when the document does not say. Speaker labels found at the start of lines
        (like <code>SML:</code>) can be mapped to actors, so each turn is attributed to its speaker.
      </p>
      <table className="intake-table docs-table">
        <thead><tr><th>Document</th><th>Author</th><th>One speaker</th><th>Speaker labels</th></tr></thead>
        <tbody>
          {included.map((f) => {
            const d = state.documents[f.path] || {};
            return (
              <tr key={f.path}>
                <td>{cleanDocName(f.name)}{f.folder && <span className="muted small"> · {f.folder}</span>}</td>
                <td><select value={d.owner || "other_actor"} aria-label={`Author of ${f.name}`} onChange={(e) => setDoc(f.path, { owner: e.target.value })}>{options}</select></td>
                <td className="narrow"><input type="checkbox" aria-label={`${f.name} has one speaker`} title="Everything in the document is stated by its author" checked={!!d.single_speaker} onChange={(e) => setDoc(f.path, { single_speaker: e.target.checked })} /></td>
                <td>
                  {Object.keys(f.labels || {}).map((l) => (
                    <label key={l} className="label-map">
                      <code>{l}:</code>
                      <select value={(d.prefixes || {})[l] || ""} onChange={(e) => setDoc(f.path, { prefixes: { ...(d.prefixes || {}), [l]: e.target.value } })}>
                        <option value="">not a speaker</option>
                        {ids.map((a) => <option key={a} value={a}>{actors[a].name}</option>)}
                      </select>
                    </label>
                  ))}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <div className="step-foot"><button type="button" className="primary" onClick={onNext}>Next: check and run →</button></div>
    </section>
  );
}

function CheckStep({ id, state, onStarted, onStep }) {
  const [budget, setBudget] = useState(undefined);
  const [error, setError] = useState(null);
  const [starting, setStarting] = useState(false);
  useEffect(() => { fetchBudget().then((b) => setBudget(b.remaining_usd)).catch(() => setBudget(null)); }, []);
  const included = state.files.filter((f) => !f.error && !(state.documents[f.path] || {}).excluded);
  const paragraphs = included.reduce((n, f) => n + f.paragraphs, 0);
  const usd = (paragraphs * state.estimate.usd) / Math.max(1, state.estimate.paragraphs);
  const notStated = included.filter((f) => ((state.documents[f.path] || {}).owner || "other_actor") === "other_actor");
  const name = (a) => state.actors[a]?.name || "—";

  const start = async () => {
    setStarting(true);
    setError(null);
    try {
      await startRun(id);
      onStarted();
    } catch (e) {
      setError(e.message);
      setStarting(false);
    }
  };

  return (
    <section className="intake-card">
      <dl className="check-list">
        <dt>Parties</dt><dd>{name(state.parties.A)} and {name(state.parties.B)}</dd>
        <dt>Documents</dt><dd>{included.length} of {state.files.length}, {paragraphs} paragraphs</dd>
        <dt>Actors</dt><dd>{Object.keys(state.actors).length}</dd>
        <dt>Author not stated</dt>
        <dd>{notStated.length ? <>{notStated.length} document{notStated.length > 1 ? "s" : ""}. Their statements are attributed from the text only. <button type="button" className="linkish" onClick={() => onStep("actors")}>Review</button></> : "none"}</dd>
        <dt>Own documents</dt>
        <dd>
          {["A", "B"].map((side) => {
            const n = included.filter((f) => (state.documents[f.path] || {}).owner === state.parties[side]).length;
            return <div key={side}>{name(state.parties[side])}: {n ? `author of ${n}` : "author of no document. Its views come only from what others report."}</div>;
          })}
        </dd>
        <dt>Estimated cost</dt>
        <dd>about {usd.toFixed(2)} USD <span className="muted small">({state.estimate.basis})</span></dd>
        <dt>Budget left</dt>
        <dd>{budget === undefined ? "…" : budget === null ? <span className="muted">not available</span> : `${budget.toFixed(2)} USD`}</dd>
        <dt>Time</dt><dd>a few minutes for this size. You can leave the page, the run goes on.</dd>
      </dl>
      {state.problems.length > 0 && (
        <div className="problems">
          <h3>To fix before the run</h3>
          <ul>{state.problems.map((p) => <li key={p}>{p}</li>)}</ul>
        </div>
      )}
      {error && <p className="error">{error}</p>}
      <div className="step-foot">
        <button type="button" className="primary" disabled={state.problems.length > 0 || starting} onClick={start}>
          {starting ? "Starting…" : "Build the topic graph"}
        </button>
      </div>
    </section>
  );
}

const STEP_TEXT = {
  ingest: ["Reading the documents", "Text, pages, and paragraphs"],
  extract: ["Finding statements", "One model call per paragraph"],
  classify: ["Sorting into facts, norms, and positions", "And who holds each view"],
  topics: ["Grouping into topics", "By meaning, then a name per topic"],
  candidates: ["Pairing statements", "Statements of both parties in a topic and layer"],
  relations: ["Labeling relations", "Agree, contradict, differ, or none"],
};
const ORDER = Object.keys(STEP_TEXT);

function RunView({ id, onBack }) {
  const [st, setSt] = useState(null);
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    let live = true;
    let timer;
    const poll = async () => {
      try {
        const s = await fetchStatus(id);
        if (!live) return;
        setSt(s);
        setNow(Date.now());
        if (s.state === "running") timer = setTimeout(poll, 1000);
      } catch {
        if (live) timer = setTimeout(poll, 3000);
      }
    };
    poll();
    const tick = setInterval(() => setNow(Date.now()), 1000);
    return () => { live = false; clearTimeout(timer); clearInterval(tick); };
  }, [id]);
  if (!st) return <p className="muted">Loading…</p>;

  const cur = ORDER.indexOf(st.step);
  const stateOf = (k, i) => (st.state === "done" || i < cur ? "done" : i === cur ? (st.state === "running" ? "active" : "stopped") : "waiting");
  const started = st.started ? new Date(st.started).getTime() : now;
  const end = st.finished ? new Date(st.finished).getTime() : now;
  const secs = Math.max(0, Math.round((end - started) / 1000));
  const spent = st.budget_before != null && st.budget_after != null ? st.budget_before - st.budget_after : null;
  const c = st.counts || {};

  return (
    <div className="run-view">
      <section className="intake-card run-steps">
        <h2>
          {st.state === "running" ? "Building the topic graph" : st.state === "done" ? "The topic graph is ready" : "The run stopped"}
          <span className="muted small"> · {Math.floor(secs / 60)}:{String(secs % 60).padStart(2, "0")}</span>
        </h2>
        <ol className="timeline">
          {ORDER.map((k, i) => {
            const s = st.steps?.[k] || {};
            const status = stateOf(k, i);
            const pct = s.total ? Math.min(100, (100 * s.done) / s.total) : null;
            return (
              <li key={k} className={`tl-${status}`}>
                <span className="tl-dot">{status === "done" ? "✓" : status === "active" ? <span className="spinner" /> : i + 1}</span>
                <div>
                  <strong>{STEP_TEXT[k][0]}</strong>
                  <span className="muted small"> {STEP_TEXT[k][1]}</span>
                  {status === "active" && pct !== null && (
                    <div className="bar" role="progressbar" aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100}>
                      <span style={{ width: `${pct}%` }} />
                    </div>
                  )}
                  {status === "active" && pct !== null && <span className="muted small">{s.done} of {s.total}</span>}
                  {status !== "waiting" && <StepResult k={k} c={c} topics={st.topics} />}
                </div>
              </li>
            );
          })}
        </ol>
        {st.error && <p className="error">{st.error}</p>}
        <div className="step-foot">
          {st.state === "done" && <a className="button primary" href={`?case=${id}`}>Open the case →</a>}
          {st.state !== "running" && <button type="button" onClick={onBack}>Back to the setup</button>}
          {spent !== null && <span className="muted small">Cost of this run: {spent.toFixed(2)} USD. Budget left: {st.budget_after.toFixed(2)} USD.</span>}
          {st.state === "running" && <span className="muted small">You can leave this page. The run goes on, and this page shows it again when you come back.</span>}
        </div>
      </section>
      <section className="intake-card build-card">
        <BuildView status={st} />
      </section>
    </div>
  );
}

function StepResult({ k, c, topics }) {
  const line = {
    ingest: c.documents != null && `${c.documents} documents, ${c.paragraphs} paragraphs`,
    extract: c.statements != null && `${c.statements} statements`,
    topics: topics?.length > 0 && `${topics.length} topics`,
    relations: c.relations != null && `${c.relations} relations`,
  }[k];
  return line ? <div className="tl-result">{line}</div> : null;
}

import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import RankingView from "../RankingView.jsx";

afterEach(() => cleanup());

const unit = (id, side, role, types, text) => ({
  id, doc: "d1", start: 0, end: 1, side, role, types, text, descriptor: "patient transport",
});

const data = {
  parties: { A: "gr", B: "rc" },
  actors: { gr: { name: "Global Relief" }, rc: { name: "Red Cross" } },
  documents: [{ id: "d1", name: "Minutes" }],
  units: [
    unit("u1", "A", "party", ["position"], "We must transport patients weekly."),
    unit("u2", "B", "party", ["position"], "We will not transport without a referral."),
    unit("u3", "A", "party", ["position"], "We need security guarantees."),
    unit("u4", "third", "evidence", ["fact"], "Roads were closed for three days."),
    unit("u5", "third", "background", ["fact"], "The weather was mild."),
  ],
  topics: [
    { id: "t1", name: "Patient transport", units: ["u1", "u2", "u4"], evidence: ["u4"], role_card: ["A"], no_topic: false,
      rank: { A: { tier: 1, position: 1, reason: "1 conflicting position pair", documents: 1 }, B: { tier: 1, position: 1, reason: "1 conflicting position pair", documents: 1 } } },
    { id: "t2", name: "Security guarantees", units: ["u3"], evidence: [], role_card: [], no_topic: false,
      rank: { A: { tier: 2, position: 2, reason: "we state a position, they state none", documents: 1 }, B: { tier: 3, position: 2, reason: "they state a position, we state none", documents: 1 } } },
  ],
  links: [{ id: "l1", a: "u1", b: "u2", label: "conflict", similarity: 0.8, nearest: true }],
  background: ["u5"],
  selection: {
    rule: "most contested", embed_on: "both", statements: 3, confirmed_links: 1,
    chosen: { setting: { method: "kmeans", k: 2, max_distance: null }, topics: 2, no_topic: 0, links_kept: 1, coverage: 1, contested_topics: 1, usable: true },
    alternative: null, after_joining: { topics: 2, no_topic: 0, links_kept: 1, coverage: 1, contested_topics: 1, moved: 0 },
    evidence: 1, background: 1, settings: [],
  },
};

function WithPerspective(props) {
  const [us, setUs] = useState("A");
  return <RankingView {...props} us={us} onUs={setUs} />;
}

describe("ranking view", () => {
  it("ranks topics by tier, switches the perspective, and shows a topic's pairs", () => {
    const open = vi.fn();
    render(<WithPerspective caseData={data} onOpenUnit={open} />);
    expect(screen.getByText("Conflict between positions")).toBeTruthy();
    expect(screen.getByText("We have a position, they do not")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "We are Red Cross" }));
    expect(screen.getByText("They have a position, we do not")).toBeTruthy();
    fireEvent.click(screen.getByText("Patient transport"));
    expect(screen.getByText("conflict")).toBeTruthy();
    fireEvent.click(screen.getAllByText("We must transport patients weekly.")[0]);
    expect(open).toHaveBeenCalledWith("d1", { start: 0, end: 1 });
    fireEvent.change(screen.getByLabelText("Search background"), { target: { value: "weather" } });
    expect(screen.getByText("The weather was mild.")).toBeTruthy();
    expect(screen.getByText("1 of 1")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Search background"), { target: { value: "snow" } });
    expect(screen.getByText("0 of 1")).toBeTruthy();
  });

  it("explains how the clustering setting was chosen and marks review evidence and outliers", () => {
    const row = (setting, topics, coverage, contested, failed = []) => ({
      setting, topics, largest: 2, no_topic: 0, links_kept: 1, coverage, contested_topics: contested, usable: failed.length === 0, failed,
    });
    const louvain = { method: "louvain", resolution: 1.25 };
    const ward = { method: "agglomerative", distance: 1.8 };
    const reviewed = {
      ...data,
      units: [
        ...data.units.map((u) => (u.id === "u4" ? { ...u, placed_by: "model" } : u)),
        { ...unit("u6", "A", "party", ["fact"], "I owe you."), outlier: true, topic: "none" },
      ],
      evidence_links: [{ id: "e1", evidence: "u4", party: "u1", label: "contradicts", votes: [] }],
      topics: [...data.topics, { id: "none", name: "No topic", units: ["u6"], evidence: [], role_card: [], no_topic: true }],
      selection: {
        ...data.selection,
        limits: { min_topics: 2, max_topics: 20, min_topic_size: 1, max_topic_share: 0.3, max_no_topic_share: 0.15, selection_rule: "most_contested", contested_within: 0.8, outlier_max_cos: 0.4, evidence_min_cos: 0.5 },
        chosen: row(louvain, 2, 0.6, 2),
        alternative: row(ward, 2, 0.7, 1),
        after_joining: { topics: 2, no_topic: 1, links_kept: 1, coverage: 0.7, contested_topics: 2, moved: 1 },
        outliers: 1,
        evidence_links: { contradicts: 1 },
        reviewed: 1,
        settings: [row(louvain, 2, 0.6, 2), row(ward, 2, 0.7, 1), row({ method: "hdbscan", min_size: 2 }, 1, 0, 0, ["too few topics"])],
      },
    };
    render(<WithPerspective caseData={reviewed} onOpenUnit={vi.fn()} />);
    expect(screen.getByText(/How the topics were chosen: Louvain, resolution 1.25, 2 topics, 70%/)).toBeTruthy();
    expect(screen.getByText("3 settings tried")).toBeTruthy();
    expect(screen.getByText("2 usable.")).toBeTruthy();
    expect(screen.getByText(/too few topics \(1\)/)).toBeTruthy();
    expect(screen.getByText(/Picking by links kept alone would give Ward, distance 1.8/)).toBeTruthy();
    fireEvent.click(screen.getByText("Patient transport"));
    expect(screen.getByText(/of all evidence 1 added by the model's review/)).toBeTruthy();
    expect(screen.getByText("Evidence that supports or contradicts a party statement (1)")).toBeTruthy();
    expect(screen.getByText("contradicts")).toBeTruthy();
    expect(screen.getByText(/evidence: 1 contradicting/)).toBeTruthy();
    expect(screen.getByText(/no link, and far from its topic/)).toBeTruthy();
  });

  it("lists failed model calls and what their statements lack", () => {
    const failed = {
      ...data,
      problems: [
        { step: "describe", problem: "describe_failed", items: ["u1", "u2"], detail: "refusal" },
        { step: "describe", problem: "describe_failed", items: ["u3"], detail: "refusal" },
      ],
    };
    render(<RankingView caseData={failed} us="A" onUs={() => {}} onOpenUnit={() => {}} />);
    expect(screen.getByText("2 model calls failed in this run")).toBeTruthy();
    expect(screen.getByText("no subject, so paired by wording alone")).toBeTruthy();
  });
});

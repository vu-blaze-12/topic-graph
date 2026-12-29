import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import Intake from "../Intake.jsx";

const running = {
  state: "running", started: new Date().toISOString(), step: "relations",
  steps: { ingest: { done: 0, total: 2 }, extract: { done: 30, total: 30 }, classify: { done: 20, total: 20 },
    topics: { done: 3, total: null }, candidates: { done: 0, total: null }, relations: { done: 4, total: 10 } },
  counts: { documents: 2, paragraphs: 30, statements: 41 }, topics: [{ name: "Food for the guards", n: 25 }, { name: "Fuel", n: 16 }],
};
const intake = {
  id: "x", title: "Camp", parties: { A: null, B: null }, actors: {}, documents: {},
  files: [], estimate: { paragraphs: 0, usd: 0, basis: "" }, problems: [], status: running,
};

beforeEach(() => {
  globalThis.fetch = vi.fn(async (url) => ({ ok: true, json: async () => (String(url).endsWith("/status") ? running : intake) }));
});
afterEach(() => cleanup());

describe("intake", () => {
  it("shows a running case as its progress, with the real counts", async () => {
    render(<Intake id="x" />);
    await screen.findByText("Building the topic graph");
    expect(screen.getByText("41 statements")).toBeTruthy();
    expect(screen.getByText("2 topics")).toBeTruthy();
    expect(screen.getByText("4 of 10")).toBeTruthy();
    expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe("40");
    expect(screen.getByRole("img", { name: "The topic graph as it is built" })).toBeTruthy();
  });
});

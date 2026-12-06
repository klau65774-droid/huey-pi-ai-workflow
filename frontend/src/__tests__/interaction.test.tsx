import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { BenchmarksTab } from "../components/BenchmarksTab";
import { HeaderNav } from "../components/HeaderNav";
import { useAnimatedNumber } from "../hooks/useAnimatedNumber";
import type { BenchmarksResponse } from "../types/api";

afterEach(() => vi.unstubAllGlobals());

describe("Console request handling", () => {
  it("keeps an abort during JSON body reading from becoming a successful response", async () => {
    const controller = new AbortController();
    let resolveBody!: (value: unknown) => void;
    let enteredBody!: () => void;
    const reading = new Promise<void>((resolve) => { enteredBody = resolve; });
    const pending = new Promise<unknown>((resolve) => { resolveBody = resolve; });
    vi.stubGlobal("fetch", vi.fn(async () => ({
      ok: true, status: 200, headers: new Headers(), json: () => {
        enteredBody();
        return pending;
      },
    })));
    const request = api.getMeta(controller.signal);
    const rejection = expect(request).rejects.toMatchObject({ name: "AbortError" });
    await reading;
    controller.abort();
    resolveBody({ stale: true });
    await rejection;
  });

  it("reports a malformed 200 payload visibly instead of installing null data", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("<!doctype html>", { status: 200 })));
    await expect(api.getBenchmarks()).rejects.toMatchObject({ code: "INVALID_RESPONSE" });
  });

  it("preserves the raw custom JSON for server-side duplicate and numeric validation", async () => {
    const fetch = vi.fn(async (_url: string, _init: RequestInit) => Response.json({}));
    vi.stubGlobal("fetch", fetch);
    const raw = '[{"id":"fixture","ram_mb":16,"ram_mb":1e400}]';
    await api.inspectCustom(raw, { ambient_temp_c: 62 });
    expect(fetch.mock.calls[0][1].body).toBe('{"nodes":' + raw + ',"ambient_temp_c":62}');
    await api.getMeta();
    expect((fetch.mock.calls[1][1].headers as Headers).has("Content-Type")).toBe(false);
  });
});

describe("Initial render and verdict presentation", () => {
  it("shows historical gate values without a current overall PASS", () => {
    const snapshot: BenchmarksResponse = {
      status: "available", verification_status: "stale", overall_pass: true, generated_at: null,
      ci_gates: { original_gate: true, other_gate: false },
      provenance: {
        upstream_commit: "7ea73730", upstream_meta_verified: true, sealed_datasets_external: true,
        sealed_dataset_count: 38, metrics_sha256: null, source_hashes_verified: false, drifted_files: ["source.py"],
      },
      tier1_workflow_conformance: null, tier2_pi4b_faults: null, tier3_resilience_redaction: null,
    };
    const html = renderToStaticMarkup(<BenchmarksTab data={snapshot} loading={false} error={null} onRefresh={() => {}} />);
    expect(html).toContain("Historical CI Gates");
    expect(html).toContain("original_gate · PASS");
    expect(html).toContain("other_gate · FAIL");
    expect(html).not.toContain("OVERALL PASS");
    expect(html).not.toContain('class="badge ok"');
  });

  it("renders one selected tab with a roving tab stop and no aria-controls", () => {
    const html = renderToStaticMarkup(<HeaderNav
      activeTab="security" onSelectTab={() => {}} resolvedTheme="light" onToggleTheme={() => {}}
    />);
    expect(html.match(/role="tablist"/g)).toHaveLength(1);
    expect(html.match(/aria-selected="true"/g)).toHaveLength(1);
    expect(html.match(/tabindex="0"/gi)).toHaveLength(1);
    expect(html).not.toContain("aria-controls");
  });

  it("renders finite non-negative telemetry on the first frame", () => {
    function Value({ target }: { target: number }) {
      return <output>{useAnimatedNumber(target, 0)}</output>;
    }
    expect(renderToStaticMarkup(<Value target={-100} />)).toBe("<output>0</output>");
    expect(renderToStaticMarkup(<Value target={Number.NaN} />)).toBe("<output>0</output>");
    expect(renderToStaticMarkup(<Value target={52} />)).toBe("<output>52</output>");
  });
});

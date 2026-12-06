import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { isAbortError } from "../api/client";
import type { MetaResponse } from "../types/api";
import {
  formatRamGb,
  mergeMetaPolicyDefaults,
  pluralize,
  resolveDeltaPresentation,
  summarizeCiGates,
  verdictTone,
} from "../utils/workflowUi";

const openapiPath = resolve(process.cwd(), "../backend/docs/openapi.json");
const openapi = JSON.parse(readFileSync(openapiPath, "utf-8")) as {
  paths: Record<string, Record<string, unknown>>;
  components: { schemas: Record<string, { properties?: Record<string, unknown> }> };
};

describe("Backend OpenAPI Contract Parity", () => {
  it("exposes all 8 locked REST routes", () => {
    const expectedPaths = [
      "/health",
      "/api/v1/meta",
      "/api/v1/presets",
      "/api/v1/inspect/preset",
      "/api/v1/inspect/custom",
      "/api/v1/lab/simulate",
      "/api/v1/security/audit",
      "/api/v1/benchmarks",
    ];
    for (const p of expectedPaths) {
      expect(openapi.paths[p]).toBeDefined();
    }
    expect(Object.keys(openapi.paths)).toHaveLength(8);
  });

  it("includes verbatim backend ci_gates, delta_classification, and isolated audit_sandbox fields", () => {
    const schemas = openapi.components.schemas;
    expect(schemas.DiffSummaryModel?.properties).toHaveProperty("delta_classification");
    expect(schemas.BenchmarksResponse?.properties).toHaveProperty("ci_gates");
    expect(schemas.BenchmarksResponse?.properties).toHaveProperty("overall_pass");
    expect(schemas.Tier3ResilienceRedactionModel?.properties).toHaveProperty("dos_checks_blocked");
    expect(schemas.Tier3ResilienceRedactionModel?.properties).toHaveProperty("dos_checks_total");
    expect(schemas.ReplayGuardModel?.properties).toHaveProperty("cache_scope");
    expect(schemas.ReplayGuardModel?.properties).toHaveProperty("recorded");
  });
});

describe("No-False-Green & UX Invariants", () => {
  it("maps VULNERABLE and FAILED strictly to danger tone (never green)", () => {
    expect(verdictTone("VULNERABLE")).toBe("danger");
    expect(verdictTone("FAILED")).toBe("danger");
    expect(verdictTone("ERROR")).toBe("danger");
    expect(verdictTone("PASSED")).toBe("ok");
    expect(verdictTone("BLOCKED")).toBe("ok");
  });

  it("derives delta badge strictly from backend delta_classification without blanket green", () => {
    expect(resolveDeltaPresentation("SECURITY_HARDENED", "blocked").tone).toBe("ok");
    expect(resolveDeltaPresentation("RESILIENCE_RECOVERED", "recovered").tone).toBe("ok");
    expect(resolveDeltaPresentation("POLICY_ENFORCED", "policy").tone).toBe("info");
    expect(resolveDeltaPresentation("DIVERGED_REVIEW", "unexpected").tone).toBe("danger");
    expect(resolveDeltaPresentation("DIVERGED_REVIEW", "unexpected").label).toBe("REVIEW REQUIRED");
  });

  it("merges async /api/v1/meta defaults only into untouched policy fields", () => {
    const fakeMeta = {
      defaults: {
        effective_ram_budget_mb: 2048,
        thermal_warn_c: 72,
        thermal_critical_c: 78,
        max_json_depth: 10,
      },
    } as MetaResponse;
    const dirty = new Set<"max_ai_ram_mb">(["max_ai_ram_mb"]);
    const merged = mergeMetaPolicyDefaults(
      { max_ai_ram_mb: 1792, thermal_warn_c: 75, thermal_critical_c: 80, max_json_depth: 12 },
      dirty,
      fakeMeta,
    );
    expect(merged.max_ai_ram_mb).toBe(1792); // user edit preserved
    expect(merged.thermal_warn_c).toBe(72); // untouched updated from meta
    expect(merged.thermal_critical_c).toBe(78);
    expect(merged.max_json_depth).toBe(10);
  });

  it("summarizes backend ci_gates verbatim without local recomputation", () => {
    const summary = summarizeCiGates({ g1: true, g2: false, g3: true });
    expect(summary.passed).toBe(2);
    expect(summary.total).toBe(3);
  });

  it("recognizes AbortError cleanly and formats units & singular/plural", () => {
    const abortErr = new DOMException("Aborted", "AbortError");
    expect(isAbortError(abortErr)).toBe(true);
    expect(isAbortError(new Error("other"))).toBe(false);
    expect(formatRamGb(2560)).toBe("2.50 GB");
    expect(pluralize(1, "redaction")).toBe("1 redaction");
    expect(pluralize(2, "redaction")).toBe("2 redactions");
  });
});

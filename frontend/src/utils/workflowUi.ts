import type { DeltaClassification, MetaResponse, VerdictStatus } from "../types/api";

export type BadgeTone = "ok" | "danger" | "warn" | "info" | "neutral";

export function verdictTone(status: VerdictStatus): BadgeTone {
  switch (status) {
    case "PASSED":
    case "BLOCKED":
      return "ok";
    case "VULNERABLE":
    case "FAILED":
    case "ERROR":
      return "danger";
  }
}

export function resolveDeltaPresentation(
  classification: DeltaClassification,
  summary: string,
): { label: string; tone: BadgeTone; detail: string } {
  switch (classification) {
    case "SECURITY_HARDENED":
      return { label: "HARDENED", tone: "ok", detail: summary };
    case "RESILIENCE_RECOVERED":
      return { label: "RECOVERED", tone: "ok", detail: summary };
    case "POLICY_ENFORCED":
      return { label: "POLICY ENFORCED", tone: "info", detail: summary };
    case "PARITY_PASS":
      return { label: "PARITY", tone: "ok", detail: summary };
    case "PARITY_BLOCK":
      return { label: "ALIGNED BLOCK", tone: "ok", detail: summary };
    case "DIVERGED_REVIEW":
      return { label: "REVIEW REQUIRED", tone: "danger", detail: summary };
  }
}

export interface PolicyFormValues {
  max_ai_ram_mb: number;
  thermal_warn_c: number;
  thermal_critical_c: number;
  max_json_depth: number;
}

export function mergeMetaPolicyDefaults(
  current: PolicyFormValues,
  dirtyFields: ReadonlySet<keyof PolicyFormValues>,
  meta: MetaResponse | null,
): PolicyFormValues {
  if (!meta) return current;
  return {
    max_ai_ram_mb: dirtyFields.has("max_ai_ram_mb")
      ? current.max_ai_ram_mb
      : meta.defaults.effective_ram_budget_mb,
    thermal_warn_c: dirtyFields.has("thermal_warn_c")
      ? current.thermal_warn_c
      : meta.defaults.thermal_warn_c,
    thermal_critical_c: dirtyFields.has("thermal_critical_c")
      ? current.thermal_critical_c
      : meta.defaults.thermal_critical_c,
    max_json_depth: dirtyFields.has("max_json_depth")
      ? current.max_json_depth
      : meta.defaults.max_json_depth,
  };
}

export function formatRamGb(mb: number): string {
  return `${(mb / 1024).toFixed(2)} GB`;
}

export function pluralize(count: number, singular: string, plural = `${singular}s`): string {
  return `${count} ${count === 1 ? singular : plural}`;
}

export function summarizeCiGates(ciGates: Record<string, boolean>): {
  passed: number;
  total: number;
  entries: Array<[string, boolean]>;
} {
  const entries = Object.entries(ciGates);
  const passed = entries.filter(([, ok]) => ok).length;
  return { passed, total: entries.length, entries };
}

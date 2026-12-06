import { AlertTriangle, CheckCircle2, Info, ShieldAlert, ShieldCheck } from "lucide-react";
import type { BadgeTone } from "../utils/workflowUi";

interface StatusBadgeProps {
  label: string;
  tone: BadgeTone;
}

export function StatusBadge({ label, tone }: StatusBadgeProps) {
  const Icon =
    tone === "ok"
      ? label.includes("BLOCK") || label.includes("HARDEN")
        ? ShieldCheck
        : CheckCircle2
      : tone === "danger"
        ? ShieldAlert
        : tone === "warn"
          ? AlertTriangle
          : Info;

  return (
    <span className={`badge ${tone}`}>
      <Icon size={12} aria-hidden="true" />
      <span>{label}</span>
    </span>
  );
}

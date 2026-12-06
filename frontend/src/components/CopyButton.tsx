import { AlertCircle, Check, Copy } from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";

interface CopyButtonProps {
  text: string;
  label?: string;
}

export function CopyButton({ text, label = "Copy" }: CopyButtonProps) {
  const [state, setState] = useState<"idle" | "copied" | "error">("idle");
  const timerRef = useRef<number | null>(null);
  const attemptRef = useRef(0);

  useLayoutEffect(() => {
    setState("idle");
    return () => {
      attemptRef.current += 1;
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    };
  }, [text]);

  const handleCopy = async () => {
    const attempt = ++attemptRef.current;
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    try {
      if (!navigator.clipboard || typeof navigator.clipboard.writeText !== "function") {
        throw new Error("Clipboard unavailable");
      }
      await navigator.clipboard.writeText(text);
      if (attempt !== attemptRef.current) return;
      setState("copied");
      timerRef.current = window.setTimeout(() => setState("idle"), 2400);
    } catch {
      if (attempt === attemptRef.current) setState("error");
    }
  };

  return (
    <span className="btn-group">
      <button type="button" className="btn" onClick={handleCopy} disabled={!text}>
        {state === "copied" ? (
          <Check size={14} aria-hidden="true" />
        ) : state === "error" ? (
          <AlertCircle size={14} aria-hidden="true" />
        ) : (
          <Copy size={14} aria-hidden="true" />
        )}
        <span>{state === "copied" ? "Copied" : state === "error" ? "Copy failed" : label}</span>
      </button>
      <span className="sr-only" role="status" aria-live="polite">
        {state === "copied" ? "Copied to clipboard" : state === "error" ? "Clipboard write failed" : ""}
      </span>
    </span>
  );
}

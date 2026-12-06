import { useEffect, useRef, useState } from "react";
import { useReducedMotion } from "./useReducedMotion";

export function useAnimatedNumber(target: number, durationMs = 240): number {
  const reduced = useReducedMotion();
  const value = Number.isFinite(target) ? Math.max(0, target) : 0;
  const instant = reduced || !Number.isFinite(durationMs) || durationMs <= 0;
  const [display, setDisplay] = useState(value);
  const currentRef = useRef(value);

  useEffect(() => {
    const startVal = currentRef.current;
    if (instant || Math.abs(value - startVal) < 0.001) {
      currentRef.current = value;
      setDisplay(value);
      return;
    }

    let rafId = 0;
    const startTime = performance.now();
    const tick = (now: number) => {
      const progress = Math.max(0, Math.min(1, (now - startTime) / durationMs));
      const eased = 1 - Math.pow(1 - progress, 3);
      const next = (1 - eased) * startVal + eased * value;
      currentRef.current = next;
      setDisplay(next);
      if (progress < 1) {
        rafId = requestAnimationFrame(tick);
      }
    };
    rafId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafId);
  }, [value, durationMs, instant]);

  return instant ? value : display;
}

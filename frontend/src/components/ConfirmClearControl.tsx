import { RotateCcw, Trash2 } from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";

interface ConfirmClearControlProps {
  label: string;
  confirmLabel?: string;
  onConfirm: () => void;
  canUndo?: boolean;
  onUndo?: () => void;
  disabled?: boolean;
}

export function ConfirmClearControl({
  label,
  confirmLabel = "Confirm",
  onConfirm,
  canUndo = false,
  onUndo,
  disabled = false,
}: ConfirmClearControlProps) {
  const [armed, setArmed] = useState(false);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const cancelRef = useRef<HTMLButtonElement | null>(null);
  const undoRef = useRef<HTMLButtonElement | null>(null);
  const groupRef = useRef<HTMLSpanElement | null>(null);
  const restoreTargetRef = useRef<"trigger" | "undo" | null>(null);

  useLayoutEffect(() => {
    if (armed) {
      cancelRef.current?.focus();
    } else if (restoreTargetRef.current) {
      const trigger = triggerRef.current?.disabled ? groupRef.current : triggerRef.current;
      const target = restoreTargetRef.current === "undo" ? undoRef.current ?? trigger : trigger;
      target?.focus();
      restoreTargetRef.current = null;
    }
  }, [armed, canUndo]);

  const handleCancel = () => {
    restoreTargetRef.current = "trigger";
    setArmed(false);
  };

  const handleConfirm = () => {
    restoreTargetRef.current = onUndo ? "undo" : "trigger";
    setArmed(false);
    onConfirm();
  };

  if (armed) {
    return (
      <span
        className="btn-group"
        role="group"
        aria-label={`Confirm ${label}`}
        onKeyDown={(e) => {
          if (e.key === "Escape") {
            e.preventDefault();
            handleCancel();
          }
        }}
      >
        <button type="button" className="btn btn-danger" onClick={handleConfirm} disabled={disabled}>
          {confirmLabel}
        </button>
        <button ref={cancelRef} type="button" className="btn" onClick={handleCancel}>
          Cancel
        </button>
      </span>
    );
  }

  return (
    <span ref={groupRef} className="btn-group" role="group" aria-label={label} tabIndex={-1}>
      <button
        ref={triggerRef}
        type="button"
        className="btn"
        onClick={() => setArmed(true)}
        disabled={disabled}
      >
        <Trash2 size={14} aria-hidden="true" />
        <span>{label}</span>
      </button>
      {canUndo && onUndo && (
        <button
          ref={undoRef}
          type="button"
          className="btn"
          onClick={() => {
            const trigger = triggerRef.current?.disabled ? groupRef.current : triggerRef.current;
            trigger?.focus();
            restoreTargetRef.current = "trigger";
            onUndo();
          }}
        >
          <RotateCcw size={14} aria-hidden="true" />
          <span>Undo</span>
        </button>
      )}
    </span>
  );
}

import { useEffect, useState, type ReactNode } from "react";
import { formatError } from "../../lib/format.ts";

export type ActionState = { kind: "busy" | "ok" | "err"; text: string } | null;

/** Run an operator action and keep its outcome next to the control that fired it (the global
 *  error banner is easy to miss on a long page). Errors are the backend's own words. */
export function useAction(): [ActionState, (label: string, fn: () => Promise<unknown>, ok?: (r: unknown) => string) => Promise<boolean>] {
  const [state, setState] = useState<ActionState>(null);
  const run = async (label: string, fn: () => Promise<unknown>, ok?: (r: unknown) => string) => {
    setState({ kind: "busy", text: `${label}…` });
    try {
      const r = await fn();
      setState({ kind: "ok", text: ok ? ok(r) : `${label} — done` });
      return true;
    } catch (e) {
      setState({ kind: "err", text: formatError(e).replace(/^\d{3}\s+/, "") });
      return false;
    }
  };
  return [state, run];
}

export function Result({ state }: { state: ActionState }) {
  if (!state) return null;
  return <div className={`mtr-result ${state.kind === "busy" ? "" : state.kind}`} role="status">{state.text}</div>;
}

/** A button that asks inside the page instead of window.confirm() (which some embedded browsers
 *  silently answer "Cancel"). First click arms it; it disarms itself after 6 s. */
export function ConfirmButton({ label, confirm, onConfirm, disabled, tone = "", title, yes = "Yes" }: {
  label: ReactNode; confirm?: string | null; onConfirm: () => void; disabled?: boolean;
  tone?: "" | "primary" | "danger"; title?: string; yes?: string;
}) {
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(false), 6000);
    return () => clearTimeout(t);
  }, [armed]);
  useEffect(() => { if (disabled) setArmed(false); }, [disabled]);
  if (!confirm) return <button className={`mtr-btn ${tone}`} disabled={disabled} title={title} onClick={onConfirm}>{label}</button>;
  if (!armed) return <button className={`mtr-btn ${tone}`} disabled={disabled} title={title} onClick={() => setArmed(true)}>{label}</button>;
  return (
    <span className="mtr-confirm">
      {confirm}
      <button className={`mtr-btn ${tone === "primary" ? "primary" : "danger"}`} onClick={() => { setArmed(false); onConfirm(); }}>{yes}</button>
      <button className="mtr-btn ghost" onClick={() => setArmed(false)}>Cancel</button>
    </span>
  );
}

export function Field({ label, children, title }: { label: string; children: ReactNode; title?: string }) {
  return <label className="mtr-field" title={title}><span>{label}</span>{children}</label>;
}

/** Numeric input that lets the operator clear/retype freely and reports NaN as null. */
export function NumIn({ value, onChange, min, max, step, placeholder, width, className }: {
  value: number | null; onChange: (v: number | null) => void; min?: number; max?: number; step?: number;
  placeholder?: string; width?: number; className?: string;
}) {
  const [text, setText] = useState(value == null ? "" : String(value));
  useEffect(() => { if ((text === "" ? null : Number(text)) !== value) setText(value == null ? "" : String(value)); }, [value]);
  return (
    <input type="number" className={className} min={min} max={max} step={step} placeholder={placeholder} style={width ? { width } : undefined}
      value={text} onChange={(e) => { setText(e.target.value); const n = Number(e.target.value); onChange(e.target.value === "" || !Number.isFinite(n) ? null : n); }} />
  );
}

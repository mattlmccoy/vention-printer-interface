import type { ReactNode } from "react";
import { fmtReadout, isUnknown, type NextKind, type Readout } from "../lib/page_header.ts";

const MAX_READOUTS = 5;

/** Shared page header (console makeover spec): title + context, the page's main buttons, 3–5 key
 *  readouts, and one "next step" callout. Purely presentational; callers pass real data only. */
export function PageHeader(props: {
  title: string;
  context?: ReactNode;
  readouts: Readout[];
  next?: { kind: NextKind; label?: string; text: ReactNode };
  actions?: ReactNode;
}) {
  const { title, context, readouts, next, actions } = props;
  if (import.meta.env.DEV && readouts.length > MAX_READOUTS) console.warn(`PageHeader "${title}": ${readouts.length} readouts, showing ${MAX_READOUTS}`);
  const shown = readouts.slice(0, MAX_READOUTS);
  return (
    <header className="ph">
      <div className="ph-top">
        <h2>{title}</h2>
        {context && <span className="ph-context">{context}</span>}
        {actions && <div className="ph-actions">{actions}</div>}
      </div>
      {(shown.length > 0 || next) && (
        <div className="ph-tiles" style={{ gridTemplateColumns: `repeat(${shown.length}, minmax(0, 1fr))${next ? " minmax(0, 1.7fr)" : ""}` }}>
          {shown.map((r) => (
            <div key={r.label} className={`ph-ro${isUnknown(r.value) ? " unknown" : ""}`}>
              <small>{r.label}</small>
              <b>{fmtReadout(r.value, r.digits)}{r.unit && !isUnknown(r.value) && <i>{r.unit}</i>}</b>
            </div>
          ))}
          {next && (
            <div className={`ph-next ${next.kind}`} role={next.kind === "warn" || next.kind === "err" ? "status" : undefined}>
              <small>{next.label ?? "Next step"}</small>
              <p>{next.text}</p>
            </div>
          )}
        </div>
      )}
    </header>
  );
}

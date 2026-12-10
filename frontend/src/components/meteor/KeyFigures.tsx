import type { Fig } from "../../lib/meteor_figures.ts";

/** The four key figures under the status strip, same place and size on every Meteor tab. */
export function KeyFigures({ figs }: { figs: Fig[] }) {
  return (
    <div className="mtr-figs">
      {figs.map((f) => (
        <div key={f.k} className="mtr-fig">
          <span className="k">{f.k}</span>
          <span className={`v ${f.tone}`}>{f.v}</span>
          <small title={f.sub}>{f.sub || " "}</small>
        </div>
      ))}
    </div>
  );
}

import { SETTINGS_GROUPS, type SettingsGroup, type SettingsIcon, type SettingsKey } from "../lib/settings_groups.ts";
import type { RowStatus } from "../lib/settings_status.ts";

/** One stroke icon per section (one set, one size, one stroke). */
const PATHS: Record<SettingsIcon, string> = {
  board: "M3 3h18v18H3zM3 9h18M3 15h18M9 3v18M15 3v18",
  pose: "M3 5h18M9 5h6v5H9zM12 10v4M5 19a7 2.5 0 1 0 14 0a7 2.5 0 1 0-14 0",
  target: "M4 12a8 8 0 1 0 16 0a8 8 0 1 0-16 0M9 12a3 3 0 1 0 6 0a3 3 0 1 0-6 0M12 1v4M12 19v4M1 12h4M19 12h4",
  ruler: "M3 17L17 3l4 4L7 21zM7 13l2 2M10 10l2 2M13 7l2 2",
  history: "M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5M12 7v5l3 2",
  pencil: "M4 20h4L19 9l-4-4L4 16zM13 7l4 4",
  camera: "M3 7h18v13H3zM8 7l2-3h4l2 3M8.5 13.5a3.5 3.5 0 1 0 7 0a3.5 3.5 0 1 0-7 0",
  sliders: "M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M14 6a2 2 0 1 0 4 0a2 2 0 1 0-4 0M8 12a2 2 0 1 0 4 0a2 2 0 1 0-4 0M16 18a2 2 0 1 0 4 0a2 2 0 1 0-4 0",
  list: "M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01",
  piston: "M5 3h14v18H5zM5 13h14M12 13V7M9 10l3-3 3 3",
  timer: "M4 13a8 8 0 1 0 16 0a8 8 0 1 0-16 0M12 9v4l3 2M9 2h6",
  drive: "M3 13h18v7H3zM5 13l2-8h10l2 8M17 16.5h.01",
  globe: "M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18",
  download: "M12 3v12M7 10l5 5 5-5M4 17v3h16v-3",
};

export function SettingsGlyph({ icon }: { icon: SettingsIcon }) {
  return <svg viewBox="0 0 24 24" aria-hidden="true"><path d={PATHS[icon]} /></svg>;
}

/** The Settings home: grouped lists, each row with its live status and a chevron. */
export function SettingsHome({ status, onOpen }: { status: (key: SettingsKey) => RowStatus; onOpen: (key: SettingsKey) => void }) {
  const col = (groups: readonly SettingsGroup[]) => (
    <div className="sgl-col">
      {groups.map((g) => (
        <section key={g.id} className={`sgl-group g-${g.id}`} aria-label={g.title}>
          <h3 className="sgl-h">{g.title}</h3>
          <div className="sgl-box">
            {g.items.map((it) => {
              const st = status(it.key);
              return (
                <button key={it.key} className="sgl-row" onClick={() => onOpen(it.key)}>
                  <span className="sgl-ico"><SettingsGlyph icon={it.icon} /></span>
                  <span className="sgl-t">{it.title}</span>
                  <span className={`sgl-s ${st.tone}`} title={st.text}>{st.text}</span>
                  <span className="sgl-chev" aria-hidden="true">›</span>
                </button>
              );
            })}
          </div>
        </section>
      ))}
    </div>
  );
  return <div className="sgl">{col(SETTINGS_GROUPS.slice(0, 1))}{col(SETTINGS_GROUPS.slice(1))}</div>;
}

/** Compact grouped list beside an open section, plus the way back to the overview. */
export function SettingsSideNav({ sel, onOpen, onBack }: { sel: SettingsKey; onOpen: (key: SettingsKey) => void; onBack: () => void }) {
  return (
    <nav className="sgl-side" aria-label="Settings sections">
      <button className="sgl-back" onClick={onBack}>‹ All settings</button>
      {SETTINGS_GROUPS.map((g) => (
        <div key={g.id} className={`sgl-side-g g-${g.id}`}>
          <div className="sgl-side-h">{g.title}</div>
          {g.items.map((it) => (
            <button key={it.key} className={`sgl-side-row${sel === it.key ? " on" : ""}`} aria-current={sel === it.key ? "page" : undefined} onClick={() => onOpen(it.key)}>
              <span className="sgl-ico sm"><SettingsGlyph icon={it.icon} /></span>{it.title}
            </button>
          ))}
        </div>
      ))}
    </nav>
  );
}

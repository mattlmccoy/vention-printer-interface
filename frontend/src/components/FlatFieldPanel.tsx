import { useEffect, useState } from "react";
import { api, type FlatFieldSummary } from "../lib/api.ts";
import { captureScienceStillOnce } from "../lib/science_still.ts";

const storage = typeof localStorage === "undefined" ? null : localStorage;
const pct = (v: number) => `${(100 * v).toFixed(1)}%`;

/** Even lighting: one photo of plain white paper measures how uneven the light is; later science
 *  photos are corrected for it. The photo as taken is always kept unchanged. */
export function FlatFieldPanel({ printing }: { printing: boolean }) {
  // undefined = not loaded (or the operator didn't answer): never shown as "none saved".
  const [saved, setSaved] = useState<FlatFieldSummary | null | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: "ok" | "warn"; text: string } | null>(null);

  const run = async (fn: () => Promise<string | null>) => {
    setBusy(true);
    setMsg(null);
    try {
      const text = await fn();
      if (text) setMsg({ tone: "ok", text });
    } catch (e) {
      setMsg({ tone: "warn", text: e instanceof Error ? e.message : String(e) });
    } finally { setBusy(false); }
  };
  useEffect(() => { void run(async () => { setSaved((await api.flatField()).flat_field); return null; }); }, []);

  const make = () => run(async () => {
    const r = await api.flatFieldMake(await captureScienceStillOnce(storage));
    setSaved(r.flat_field);
    return "Saved. Shift the paper a little and press Check to test it on a new photo.";
  });
  const check = () => run(async () => {
    const r = await api.flatFieldCheck(await captureScienceStillOnce(storage));
    return `New photo: brightness varies ${pct(r.before)} as taken, ${pct(r.after)} corrected.`;
  });
  const remove = () => {
    if (!window.confirm("Remove the lighting correction? New photos will be saved uncorrected.")) return;
    void run(async () => { setSaved((await api.flatFieldRemove()).flat_field); return "Removed."; });
  };

  return (
    <>
      <div className="hint" style={{ marginTop: 0 }}>
        Move the recoater to the capture pose and lay clean, plain white paper flat on the bed so it fills the photo.
        Use the same lights as when you print. Redo this if the camera, its photo size or the lights change.
        Never use printed powder: stray ink would be treated as shadow and hidden.
      </div>
      {printing && <div className="lock">printing in progress — this is disabled until the print finishes</div>}
      <div style={{ marginTop: 12 }}>
        {saved === undefined ? <span className="hint">{busy ? "loading…" : "unknown: the operator didn't answer"}</span>
          : saved === null ? <span className="hint">No correction saved. Photos are stored as taken.</span>
          : <span>Correction in use for {saved.image_size[0]}x{saved.image_size[1]} photos. The light varied {pct(saved.unevenness)} across the paper.</span>}
      </div>
      <div className="actions one tight" style={{ marginTop: 12 }}>
        <button className="cta primary" disabled={printing || busy} onClick={make}>{busy ? "working…" : "Photograph blank paper"}</button>
        {saved && <button className="cta" disabled={printing || busy} onClick={check}>Check</button>}
        {saved && <button className="cta" disabled={printing || busy} onClick={remove}>Remove</button>}
      </div>
      {msg && <div className={msg.tone === "ok" ? "okline" : "warnline"} style={{ marginTop: 8 }}>{msg.text}</div>}
    </>
  );
}

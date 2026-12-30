/** The four key figures at the top of each Meteor tab, from the real Meteor/operator responses.
 *  Unknown is "—" with the reason underneath, never a healthy-looking value. Field sources are the
 *  operator endpoints in lib/api.ts (captured: lib/fixtures/meteor_20261209.json). */
import type { MeteorCalibration, MeteorCfg, MeteorHealth, MeteorOverview, MeteorSafety, MeteorSwaths, MeteorTelemetry } from "./api.ts";
import type { EncoderLive } from "./encoder.ts";
import { parseMissing, parseVoltages } from "./meteor.ts";
import { ago, fmtHz, headLabel, swathProgress } from "./meteorHealth.ts";
import type { NozzleUsage } from "./nozzle_coverage.ts";
import type { PrintSnap } from "./telemetry.ts";

export type Tone = "ok" | "warn" | "bad" | "";
export interface Fig { k: string; v: string; sub: string; tone: Tone }

const fig = (k: string, v: string, sub: string, tone: Tone = ""): Fig => ({ k, v, sub, tone });
const unknown = (k: string, why = "not read yet"): Fig => fig(k, "—", why);
const clock = (t: number) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

type PrintLite = Pick<PrintSnap, "state" | "layer" | "n_layers" | "step_index" | "n_steps">;

export function liveFigures(i: { print: PrintLite | null; swaths: MeteorSwaths | null; encoder: EncoderLive | null }): Fig[] {
  const p = i.print, sw = i.swaths, enc = i.encoder;
  const printing = p && (p.state === "running" || p.state === "paused") && p.n_layers > 0;
  const layer = !p ? unknown("Layer")
    : printing ? fig("Layer", `${p.layer} of ${p.n_layers}`, `step ${p.step_index + 1} of ${p.n_steps}`, p.state === "paused" ? "warn" : "")
    : unknown("Layer", "no print running");
  let swaths: Fig;
  if (!sw) swaths = unknown("Swaths");
  else if (!sw.jobid) swaths = unknown("Swaths", "no Meteor job");
  else {
    const g = swathProgress(sw.swaths, sw.swaths_required);
    swaths = g.total ? fig("Swaths", `${g.printed} of ${g.total}`, g.current ? `printing swath ${g.current}` : "printed")
      : unknown("Swaths", `Meteor lists none for ${sw.jobid}`);
  }
  const fire = sw ? fig("Fire frequency", fmtHz(sw.encoder.frequency_hz),
    sw.encoder.pd_count != null ? `${sw.encoder.pd_count.toLocaleString()} product detects` : "product detects unknown") : unknown("Fire frequency");
  const fit = !enc ? unknown("Encoder fit")
    : enc.fit ? fig("Encoder fit", `${enc.fit.rms_mm.toFixed(3)} mm`, `rms · lag ${Math.round(enc.fit.lag_ms)} ms`)
    : fig("Encoder fit", "no fit", enc.fit_reason ?? enc.error ?? "not enough samples");
  return [layer, swaths, fire, fit];
}

export function operateFigures(i: { tel: MeteorTelemetry | null; ov: MeteorOverview | null; safety: MeteorSafety | null }): Fig[] {
  const t = i.tel;
  const spot = !t ? unknown("At spittoon")
    : t.at_spittoon ? fig("At spittoon", "yes", t.printhead_mm != null ? `printhead at ${t.printhead_mm} mm` : "", "ok")
    : fig("At spittoon", "no", t.printhead_mm == null ? "printhead position unknown" : `printhead at ${t.printhead_mm} mm · spittoon ${t.spittoon_mm ?? "?"} mm`);
  const last = t?.spits?.length ? t.spits[t.spits.length - 1] : null;
  const spit = !t ? unknown("Last spit")
    : last ? fig("Last spit", clock(last.t), `×${last.count.toLocaleString()} · ${last.reason}`)
    : fig("Last spit", "none", "this session");
  const ov = i.ov;
  let queue: Fig;
  if (!ov) queue = unknown("Queue");
  else if (!Array.isArray(ov.queue)) queue = unknown("Queue", ov.queue?.error ?? "Meteor didn't answer");
  else if (ov.current_job?.jobId) queue = fig("Queue", ov.current_job.jobId, `${ov.current_job.jobState ?? ""} · ${ov.current_job.printedNum ?? 0} printed`);
  else queue = ov.queue.length ? fig("Queue", `${ov.queue.length} queued`, "not started") : fig("Queue", "empty", typeof ov.print_mode === "string" ? `print mode ${ov.print_mode}` : "");
  const s = i.safety;
  const muted = !s ? unknown("Muted")
    : fig("Muted", s.muted.length ? `${s.muted.length} board${s.muted.length > 1 ? "s" : ""}` : "none",
      s.estop_stops_head ? "E-STOP also stops the heads" : "E-STOP does not stop the heads", s.muted.length ? "warn" : "");
  return [spot, spit, queue, muted];
}

export function healthFigures(h: MeteorHealth | null): Fig[] {
  if (!h) return [unknown("Head temperature"), unknown("Heads"), unknown("Power watchdog"), unknown("Errors today")];
  const first = h.heads[0] ?? null;
  const limit = h.rules.temp_limit_c;
  const hot = first?.temp_c != null && limit != null && first.temp_c >= limit;
  const temp = first?.temp_c != null
    ? fig("Head temperature", `${first.temp_c.toFixed(1)} °C`, headLabel(first.key), hot ? "bad" : "")
    : unknown("Head temperature", first ? headLabel(first.key) : h.discovered ? "no heads answered" : "finding heads…");
  const heads = fig("Heads", String(h.heads.length), `read every ${h.temp_period_s} s`);
  const wd = h.watchdog.armed
    ? fig("Power watchdog", "armed", `${h.watchdog.timeout_s} s · renewed ${ago(h.now, h.watchdog.last_renewal)}`, "ok")
    : fig("Power watchdog", "off", "not armed");
  const day = new Date(h.now * 1000).toDateString();
  const today = h.events.filter((e) => e.kind === "error" && new Date(e.t * 1000).toDateString() === day);
  const errs = fig("Errors today", String(today.length), `different messages · ${today.filter((e) => e.paused).length} paused the print`, today.length ? "warn" : "");
  return [temp, heads, wd, errs];
}

export function nozzleFigures(i: { cal: MeteorCalibration | null; headType: string | null; usage: NozzleUsage | null }): Fig[] {
  const cal = i.cal;
  let missing: Fig, volt: Fig;
  if (!cal) { missing = unknown("Missing nozzles"); volt = unknown("Head voltage"); } else {
    const planes = Object.values((cal.MissingNozzles ?? {}) as Record<string, string>);
    const n = planes.reduce((a, s) => a + parseMissing(s).length, 0);
    missing = fig("Missing nozzles", String(n), "Meteor's list", n ? "warn" : "");
    const hv = (cal.HeadVoltages ?? {}) as Record<string, Record<string, string>>;
    const heads = Object.values(hv).flatMap((plane) => Object.values(plane));
    const v = heads.length ? parseVoltages(heads[0])[0] : null;
    volt = v != null ? fig("Head voltage", `${v.toFixed(1)} V`, heads.length > 1 ? `head 1 of ${heads.length}` : "head 1") : unknown("Head voltage", "not reported");
  }
  const u = i.usage;
  if (!u) return [missing, volt, unknown("Nozzles used", "pick a job below"), unknown("Under the part", "pick a job below")];
  const span = u.used_span ? u.used_span[1] - u.used_span[0] + 1 : 0;
  const hits = u.missing.filter((m) => m.hits_part).length;
  return [missing, volt,
    fig("Nozzles used", String(span), `${Math.round((100 * span) / u.nozzles_per_head)}% of the head · ${u.job}`),
    fig("Under the part", String(hits), `missing nozzles that hit it · ${u.missing.length} missing`, hits ? "bad" : "ok")];
}

export function setupFigures(i: { cfg: MeteorCfg | null; tel: MeteorTelemetry | null; encoder: EncoderLive | null }): Fig[] {
  const c = i.cfg;
  const wf = !c ? unknown("Waveforms")
    : fig("Waveforms", String(c.waveforms.length), c.waveforms.length ? `slots ${c.waveforms.map((w) => w.idx).join(", ")}` : "none configured");
  const live = !c ? unknown("Live voltages")
    : c.force_immediate_voltage_update === "1" ? fig("Live voltages", "on", "voltage changes apply mid-print")
    : c.force_immediate_voltage_update == null ? fig("Live voltages", "not set", "not in Meteor's config")
    : fig("Live voltages", "off", "mid-print changes wait");
  const e = i.encoder;
  const calib = !e ? unknown("Encoder cal")
    : e.calibration ? fig("Encoder cal", `${e.calibration.scale_ppm} ppm`, `scale · lag ${Math.round(e.calibration.lag_ms)} ms`)
    : fig("Encoder cal", "none", "run the sweep below");
  const hz = i.tel?.base_freq_hz ?? c?.tickle_freq_hz ?? null;
  const freq = hz == null ? unknown("Spit / tickle")
    : fig("Spit / tickle", `${Math.round(hz)} Hz`, c?.tickle_enabled == null ? "idle tickle not set" : c.tickle_enabled ? "idle tickle on" : "idle tickle off");
  return [wf, live, calib, freq];
}

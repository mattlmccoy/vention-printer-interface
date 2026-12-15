/** Print settings edits as changes, not whole-plan copies (lab 2026-12-15: "the print parameters
 *  don't seem to persist"). A form saves only the fields the operator changed, so a stale copy
 *  can't revert something saved elsewhere, and a reload keeps unsaved edits instead of wiping
 *  them. Phase objects (printing, thin_precoat, ...) are compared field by field. */

type Plan = Record<string, unknown>;

const isObj = (v: unknown): v is Plan => typeof v === "object" && v !== null && !Array.isArray(v);
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** The fields of ``edited`` that differ from ``base`` (one level into nested objects). */
export function planDiff(base: Plan, edited: Plan): Plan {
  const out: Plan = {};
  for (const [k, v] of Object.entries(edited)) {
    const b = base[k];
    if (isObj(v) && isObj(b)) {
      const sub: Plan = {};
      for (const [sk, sv] of Object.entries(v)) if (!same(sv, b[sk])) sub[sk] = sv;
      if (Object.keys(sub).length) out[k] = sub;
    } else if (!same(v, b)) {
      out[k] = v;
    }
  }
  return out;
}

/** ``server`` (just reloaded) with the unsaved edits (``base`` -> ``edited``) laid on top. A field
 *  the operator itself changed since ``base`` (e.g. a selected job's layer count) keeps the
 *  operator's value. */
export function rebasePlan(server: Plan, base: Plan, edited: Plan): Plan {
  const out: Plan = { ...server };
  for (const [k, v] of Object.entries(planDiff(base, edited))) {
    if (isObj(v) && isObj(server[k])) {
      const s = server[k] as Plan;
      const b = isObj(base[k]) ? (base[k] as Plan) : {};
      const merged: Plan = { ...s };
      for (const [sk, sv] of Object.entries(v)) if (same(s[sk], b[sk])) merged[sk] = sv;
      out[k] = merged;
    } else if (same(server[k], base[k])) {
      out[k] = v;
    }
  }
  return out;
}

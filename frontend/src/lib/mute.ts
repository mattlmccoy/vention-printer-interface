import type { MeteorSafety } from "./api.ts";

/** Which row pairs of one head are muted (force white), as VPI set them. */
export function mutedParts(s: MeteorSafety | null, pcc: number, hdc: number, head: number): { rows12: boolean; rows34: boolean } {
  const board = s?.muted.find((m) => m.pcc === pcc && m.hdc === hdc);
  if (!board) return { rows12: false, rows34: false };
  if (board.whole_board) return { rows12: true, rows34: true };
  const p = board.parts.find((x) => x.head === head)?.part;
  return { rows12: p === "rows12" || p === "all", rows34: p === "rows34" || p === "all" };
}

const PART_TEXT: Record<string, string> = { rows12: "rows 1–2", rows34: "rows 3–4", all: "all rows" };

/** One line for the Meteor page banner while anything prints blank; null when nothing is muted. */
export function mutedSummary(s: MeteorSafety | null): string | null {
  if (!s || s.muted.length === 0) return null;
  const parts = s.muted.map((m) => m.whole_board
    ? `the whole of HDC ${m.pcc}:${m.hdc} (set by E-STOP)`
    : `${m.parts.map((p) => `head ${p.head} ${PART_TEXT[p.part] ?? p.part}`).join(", ")} (HDC ${m.pcc}:${m.hdc})`);
  return `Printing blank: ${parts.join("; ")}.`;
}

/** One-line state of a head for the folded Mute card. */
export function muteLine(m: { rows12: boolean; rows34: boolean }): string {
  if (m.rows12 && m.rows34) return "whole head muted";
  if (m.rows12) return "rows 1–2 muted";
  if (m.rows34) return "rows 3–4 muted";
  return "nothing muted";
}

/** Meteor › Operate › Outputs: the PCC's four spare GPIO outputs. */
export type OutputRule = "manual" | "printing" | "cleaning";
export type MeteorOutput = { output: number; name: string; rule: OutputRule; state: boolean | null; changed_at: number | null };
export type MeteorOutputs = { outputs: MeteorOutput[]; rules: OutputRule[]; last_error: string | null };

export const RULE_LABEL: Record<OutputRule, string> = {
  manual: "manual",
  printing: "on while printing",
  cleaning: "on during a timed clean",
};

/** What the console shows for an output's state (Meteor doesn't report it: this is what VPI set). */
export function stateText(o: MeteorOutput): string {
  if (o.state == null) return o.rule === "manual" ? "not set yet" : "waiting for the rule";
  return o.state ? "on" : "off";
}

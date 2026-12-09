/** Jobs page list shaping. Archived jobs (under the hot folder's _archive/) get their own collapsible
 *  section so the active queue stays short; order within each group is preserved. */
export function splitArchived<T extends { path: string; archived?: boolean }>(
  jobs: readonly T[],
  selectedPath: string | null = null,
): { active: T[]; archived: T[]; selectedIsArchived: boolean } {
  const active = jobs.filter((x) => !x.archived);
  const archived = jobs.filter((x) => !!x.archived);
  // Open the archived section by default when the selected job lives there, so it's never hidden.
  const selectedIsArchived = selectedPath != null && archived.some((x) => x.path === selectedPath);
  return { active, archived, selectedIsArchived };
}

/** The project / run-order label the lab writes into a job's job_info.json (served as `label`). */
export type JobLabel = {
  project?: string; name?: string; what?: string; status?: string; run_order?: number | null; run_when?: string;
};

/** Jobs grouped by label.project ("Unlabeled" when absent). A project holding a run_next job comes
 *  first and groups whose jobs are all obsolete come last (collapsed); otherwise groups keep the order
 *  they first appear in. Inside a group, jobs sort by run_order (none last), else keep input order. */
export function groupByProject<T extends { label?: JobLabel | null }>(
  jobs: readonly T[],
): { project: string; jobs: T[]; collapsed: boolean }[] {
  const groups = new Map<string, T[]>();
  for (const j of jobs) {
    const p = j.label?.project || "Unlabeled";
    groups.set(p, [...(groups.get(p) ?? []), j]);
  }
  const rank = (js: T[]) =>
    js.some((j) => j.label?.status === "run_next") ? 0 : js.every((j) => j.label?.status === "obsolete") ? 2 : 1;
  const order = (j: T) => j.label?.run_order ?? Number.POSITIVE_INFINITY;
  return [...groups.entries()]
    .map(([project, js]) => ({ project, jobs: [...js].sort((a, b) => order(a) - order(b)), collapsed: rank(js) === 2 }))
    .sort((a, b) => rank(a.jobs) - rank(b.jobs));
}

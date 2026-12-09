import { test } from "node:test";
import assert from "node:assert/strict";
import { groupByProject, splitArchived } from "./job_list.ts";

const j = (name: string, archived?: boolean) => ({ name, path: `/h/${name}`, archived });

test("splitArchived keeps order and separates archived jobs", () => {
  const { active, archived } = splitArchived([j("a"), j("b", true), j("c", false), j("d", true)]);
  assert.deepEqual(active.map((x) => x.name), ["a", "c"]);
  assert.deepEqual(archived.map((x) => x.name), ["b", "d"]);
});

test("the archived section opens by itself when the selected job is archived", () => {
  const jobs = [j("a"), j("b", true)];
  assert.equal(splitArchived(jobs, "/h/b").selectedIsArchived, true);
  assert.equal(splitArchived(jobs, "/h/a").selectedIsArchived, false);
  assert.equal(splitArchived(jobs, null).selectedIsArchived, false);
});

// Labels as the lab's labeling tool writes them into job_info (captured 2026-12-09 from the hot folder).
const L = (project: string, status: string, run_order: number | null) => ({ project, name: project, status, run_order });
const lj = (name: string, label: ReturnType<typeof L> | null) => ({ name, path: `/h/${name}`, label });

test("groupByProject puts the project with a run_next job first and orders it by run_order", () => {
  const jobs = [
    lj("slab", L("Ink grey-level slabs (2026-11-12)", "not_scheduled", null)),
    lj("cube", L("Final campaign DoE (2026-12)", "run_next", 4)),
    lj("fill", L("Final campaign DoE (2026-12)", "run_next", 2)),
    lj("order", L("Final campaign DoE (2026-12)", "run_next", 1)),
    lj("fr", L("Final campaign DoE (2026-12)", "optional", 3)),
  ];
  const g = groupByProject(jobs);
  assert.deepEqual(g.map((x) => x.project), ["Final campaign DoE (2026-12)", "Ink grey-level slabs (2026-11-12)"]);
  assert.deepEqual(g[0].jobs.map((x) => x.name), ["order", "fill", "fr", "cube"]);
});

test("unlabeled jobs get their own group, all-obsolete groups start collapsed, and order is otherwise kept", () => {
  const jobs = [
    lj("old2", L("Early FGM prints (2026-09-23)", "obsolete", null)),
    lj("x", null),
    lj("old1", L("Early FGM prints (2026-09-23)", "obsolete", null)),
    lj("cal", L("HEATR rig calibration (2026-10-11)", "status_unknown", null)),
  ];
  const g = groupByProject(jobs);
  assert.deepEqual(g.map((x) => [x.project, x.collapsed]), [
    ["Unlabeled", false], ["HEATR rig calibration (2026-10-11)", false], ["Early FGM prints (2026-09-23)", true],
  ]);
  assert.deepEqual(g[2].jobs.map((x) => x.name), ["old2", "old1"]);
});

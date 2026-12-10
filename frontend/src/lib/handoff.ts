// Hand-off from RFAM Suite: the suite opens the console with ?open=<job folder> (or a file inside it,
// such as job_info.json or a layer TIFF). Pure: no DOM.

/** The handed-off path in a query string, or null. */
export function handoffPath(search: string): string | null {
  const p = new URLSearchParams(search).get("open");
  return p && p.trim() ? p.trim() : null;
}

/** The job folder: the path itself, or its parent when it names a file inside the job. */
export function jobFolder(path: string): string {
  const trimmed = path.replace(/[\\/]+$/, "");
  const name = trimmed.split(/[\\/]/).pop() ?? "";
  if (!/\.(json|tiff?|png|pdf|txt)$/i.test(name)) return trimmed;
  return trimmed.slice(0, trimmed.length - name.length).replace(/[\\/]+$/, "");
}

/** The query string with ?open removed, so a reload doesn't select the job again. */
export function withoutOpen(search: string): string {
  const q = new URLSearchParams(search);
  q.delete("open");
  const s = q.toString();
  return s ? `?${s}` : "";
}

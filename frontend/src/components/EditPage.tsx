import { useEffect, useState } from "react";
import { clearHidden, clearLayout, loadHidden, saveHidden } from "../lib/board_layout.ts";

const store = typeof localStorage === "undefined" ? null : localStorage;

export interface EditPageState {
  page: string; editing: boolean; epoch: number; hidden: ReadonlySet<string>;
  start(): void; done(): void; reset(): void; toggleHidden(id: string): void;
}

/** Edit page mode for one page key: editing on/off, the page's hidden quick actions, and Reset
 *  (clears the saved layout + hidden set; `epoch` changes so the page's <Board key={epoch}> remounts). */
export function useEditPage(page: string): EditPageState {
  const [editing, setEditing] = useState(false);
  const [epoch, setEpoch] = useState(0);
  const [hidden, setHidden] = useState<ReadonlySet<string>>(() => loadHidden(store, page));
  useEffect(() => { setHidden(loadHidden(store, page)); }, [page]);
  return {
    page, editing, epoch, hidden,
    start: () => setEditing(true),
    done: () => setEditing(false),
    reset: () => { clearLayout(store, page); clearHidden(store, page); setHidden(new Set()); setEpoch((e) => e + 1); },
    toggleHidden: (id) => {
      const next = new Set(hidden);
      if (next.has(id)) next.delete(id); else next.add(id);
      saveHidden(store, page, next);
      setHidden(next);
    },
  };
}

export function EditPageButton({ ep }: { ep: EditPageState }) {
  if (ep.editing) return null;
  return <button className="small edit-page-btn" onClick={ep.start} title="rearrange the boxes on this page">✎ Edit page</button>;
}

export function EditBar({ ep }: { ep: EditPageState }) {
  if (!ep.editing) return null;
  return (
    <div className="editbar" role="status">
      <span>Drag boxes to rearrange this page. Fixed bars stay put; untick a quick action to hide it here.</span>
      <span className="sp">
        <button className="small ghost" onClick={ep.reset}>Reset to default</button>
        <button className="small primary" onClick={ep.done}>Done</button>
      </span>
    </div>
  );
}

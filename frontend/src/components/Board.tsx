import { useMemo, useState, type ReactNode } from "react";
import {
  closestCorners, DndContext, DragOverlay, KeyboardSensor, PointerSensor, useDroppable, useSensor, useSensors,
  type DragEndEvent, type DragOverEvent, type DragStartEvent,
} from "@dnd-kit/core";
import { SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { loadLayout, moveItem, resolveLayout, saveLayout, type Layout } from "../lib/board_layout.ts";

const store = typeof localStorage === "undefined" ? null : localStorage;
const colId = (i: number) => `col-${i}`;

/** Arrange boxes (2026-12-11): a page's boxes in columns, rearranged by drag in Edit page mode and
 *  remembered per page on this computer. `items` maps a stable id to its box; null/false = the box
 *  renders nothing right now (it keeps its slot). Remount with `key` to re-read after a reset. */
export function Board({ page, defaults, items, editing, widths }: {
  page: string; defaults: Layout; items: Record<string, ReactNode>; editing: boolean; widths?: string;
}) {
  const ids = Object.keys(items);
  const [layout, setLayout] = useState<Layout>(() => resolveLayout(loadLayout(store, page), defaults, ids));
  const [active, setActive] = useState<string | null>(null);
  // the code can add/remove boxes between renders; reconcile without losing saved slots
  const idKey = ids.join("|");
  const cols = useMemo(() => resolveLayout(layout, defaults, ids), [layout, idKey]);
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const shown = (id: string) => items[id] != null && items[id] !== false;
  const where = (id: string): [number, number] => {
    const m = /^col-(\d+)$/.exec(id);
    if (m) return [Number(m[1]), cols[Number(m[1])]?.length ?? 0];
    const c = cols.findIndex((col) => col.includes(id));
    return [c, c < 0 ? -1 : cols[c].indexOf(id)];
  };
  const onOver = (e: DragOverEvent) => {
    if (!e.over) return;
    const [from] = where(String(e.active.id));
    const [to, idx] = where(String(e.over.id));
    if (from < 0 || to < 0 || from === to) return;
    setLayout(moveItem(cols, String(e.active.id), to, idx));
  };
  const onEnd = (e: DragEndEvent) => {
    setActive(null);
    let next = cols;
    if (e.over) {
      const [to, idx] = where(String(e.over.id));
      if (to >= 0) next = moveItem(cols, String(e.active.id), to, idx);
    }
    setLayout(next);
    saveLayout(store, page, next);
  };
  const single = defaults.length === 1;
  return (
    <DndContext sensors={sensors} collisionDetection={closestCorners}
      onDragStart={(e: DragStartEvent) => setActive(String(e.active.id))} onDragOver={onOver} onDragEnd={onEnd}
      onDragCancel={() => setActive(null)}>
      <div className={`board${editing ? " editing" : ""}`} data-board={page}
        style={{ gridTemplateColumns: widths ?? (single ? "minmax(0, 1fr)" : "minmax(0, 1.35fr) minmax(0, 1fr)") }}>
        {cols.map((col, i) => (
          <Column key={i} id={colId(i)} ids={col.filter(shown)}>
            {col.filter(shown).map((id) => <Item key={id} id={id} editing={editing}>{items[id]}</Item>)}
          </Column>
        ))}
      </div>
      <DragOverlay>{active ? <div className="board-lift">{items[active]}</div> : null}</DragOverlay>
    </DndContext>
  );
}

function Column({ id, ids, children }: { id: string; ids: string[]; children: ReactNode }) {
  const { setNodeRef, isOver } = useDroppable({ id });
  return (
    <SortableContext id={id} items={ids} strategy={verticalListSortingStrategy}>
      <div ref={setNodeRef} className={`board-col${isOver ? " over" : ""}`}>{children}</div>
    </SortableContext>
  );
}

function Item({ id, editing, children }: { id: string; editing: boolean; children: ReactNode }) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id, disabled: !editing });
  return (
    <div ref={setNodeRef} data-box={id} className={`board-item${isDragging ? " dragging" : ""}`}
      style={{ transform: CSS.Transform.toString(transform), transition }} {...(editing ? { ...attributes, ...listeners } : {})}>
      <div className="board-wig">{children}</div>
    </div>
  );
}

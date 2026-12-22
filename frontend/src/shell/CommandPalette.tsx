import { useId, useState } from "react";
import type { KeyboardEvent } from "react";
import { Dialog } from "../design";
export interface PaletteItem {
  id: string;
  label: string;
  run: () => void;
}
/** True when every character of `query` appears in `text` in order (case-insensitive). */
export function fuzzyMatch(query: string, text: string): boolean {
  const q = query.toLowerCase().replace(/\s+/g, "");
  const t = text.toLowerCase();
  let i = 0;
  for (const ch of t) if (ch === q[i]) i += 1;
  return i === q.length;
}
export function CommandPalette({ items, onClose }: { items: PaletteItem[]; onClose: () => void }) {
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const base = useId();
  const listId = `${base}-list`;
  const shown = items.filter((i) => fuzzyMatch(query, i.label));
  const index = Math.min(active, Math.max(0, shown.length - 1));
  const optionId = (i: number) => `${base}-opt-${i}`;
  const choose = (item: PaletteItem) => {
    onClose();
    item.run();
  };
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive(shown.length ? (index + 1) % shown.length : 0);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive(shown.length ? (index - 1 + shown.length) % shown.length : 0);
    } else if (e.key === "Enter" && shown[index]) {
      e.preventDefault();
      choose(shown[index]);
    }
  };
  return (
    <Dialog title="Command palette" onClose={onClose}>
      <input
        className="dpe-palette__input"
        type="text"
        role="combobox"
        aria-label="Search pages and actions"
        aria-expanded="true"
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={shown.length ? optionId(index) : undefined}
        value={query}
        onChange={(e) => {
          setQuery(e.target.value);
          setActive(0);
        }}
        onKeyDown={onKeyDown}
      />
      <ul id={listId} role="listbox" aria-label="Results" className="dpe-palette__list">
        {shown.map((item, i) => (
          // Options are driven from the combobox input, so the listbox needs no own key handler.
          <li
            key={item.id}
            id={optionId(i)}
            role="option"
            aria-selected={i === index}
            className={i === index ? "dpe-palette__option dpe-palette__option--active" : "dpe-palette__option"}
            onClick={() => choose(item)}
          >
            {item.label}
          </li>
        ))}
      </ul>
      {shown.length === 0 ? <p role="status">No matches.</p> : null}
    </Dialog>
  );
}

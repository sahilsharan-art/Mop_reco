import { useEffect, useRef, type ComponentType, type ReactNode } from "react";
import { useUiState } from "../../lib/uiState";
import { ChevronDown, ChevronLeft, ChevronRight, ChevronUp } from "lucide-react";
import { display, type Row } from "../../lib/api";
import { label } from "../table-utils";
import { Button } from "../ui";

/** A server-paged footer: "Page 2 of 7 · 340 records". */
export function Pager({
  offset,
  total,
  limit = 50,
  setOffset,
}: {
  offset: number;
  total: number;
  limit?: number;
  setOffset: (n: number) => void;
}) {
  const pages = Math.max(1, Math.ceil(total / limit));
  return (
    <div className="pagination">
      <span>
        Page {Math.floor(offset / limit) + 1} of {pages} · {total.toLocaleString("en-IN")} records
      </span>
      <Button variant="icon" aria-label="Previous page" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>
        <ChevronLeft size={17} />
      </Button>
      <Button variant="icon" aria-label="Next page" disabled={offset + limit >= total} onClick={() => setOffset(offset + limit)}>
        <ChevronRight size={17} />
      </Button>
    </div>
  );
}

export type Col = {
  key: string;
  title?: string;
  /** a custom cell; the default formats the value by its column name (rupees, DD/MM/YYYY, counts) */
  cell?: (row: Row, index: number) => ReactNode;
  numeric?: boolean;
};

/** A plain read-only grid. Money and dates are formatted by column name in one place (`display`). */
export function Grid({
  columns,
  rows,
  rowKey,
  empty = "Nothing here for this selection.",
  tone,
  footer,
}: {
  columns: Col[];
  rows: Row[];
  rowKey: (row: Row, index: number) => string;
  empty?: string;
  tone?: (row: Row) => string | undefined;
  /** shown inside the scrolling box after the last row (a load-more marker, or a note) */
  footer?: ReactNode;
}) {
  return (
    <div className="table-scroll">
      <table>
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c.key}>{c.title ?? label(c.key)}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={rowKey(row, i)} data-tone={tone?.(row)}>
              {columns.map((c, ci) => (
                <td key={c.key} className={`${ci === 0 ? "sticky-cell" : ""} ${c.numeric || typeof row[c.key] === "number" ? "numeric" : ""}`}>
                  {c.cell ? c.cell(row, i) : display(row[c.key], c.key)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {rows.length === 0 ? (
        <div className="empty-state">
          <p>{empty}</p>
        </div>
      ) : null}
      {footer}
    </div>
  );
}

/** Placed after the last loaded row of a long list: when it scrolls into view, `onVisible` asks for the next rows. `token` changes with every load so a marker
 * still in view after a load asks again. Nothing is asked while `disabled` (all rows loaded, a load in progress, or a failed load). */
export function LoadMore({ onVisible, disabled, token, children }: { onVisible: () => void; disabled: boolean; token: number; children?: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const cb = useRef(onVisible);
  cb.current = onVisible;
  useEffect(() => {
    const node = ref.current;
    if (!node || disabled || typeof IntersectionObserver === "undefined") return;
    const obs = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) cb.current();
    }, { rootMargin: "300px" });
    obs.observe(node);
    return () => obs.disconnect();
  }, [disabled, token]);
  return (
    <div ref={ref} className="load-more muted" aria-live="polite">
      {children}
    </div>
  );
}

/** A collapsible section whose header always shows its count, and whose body is only built (and fetched) once opened. */
/**
 * A section that opens and closes. Two ways to hold its state: the caller passes `open` + `setOpen` (as before), or passes `stateKey` and the section keeps
 * `open` itself in the remembered UI state (lib/uiState.ts), so it is as the person left it after leaving the screen and after a refresh. A caller that must
 * also KNOW whether it is open (to read data only when it is) reads the same key with useUiState(stateKey, false). Without `stateKey` nothing changes.
 */
export function Collapsible({
  title,
  meta,
  open,
  setOpen,
  stateKey,
  icon: Icon,
  card = false,
  children,
}: {
  title: string;
  meta?: string;
  open?: boolean;
  setOpen?: (v: boolean) => void;
  stateKey?: string;
  /** shown left of the title in the card look */
  icon?: ComponentType<{ size?: number; "aria-hidden"?: boolean }>;
  /** the dock look: a card whose whole header is the toggle; an open card spans the full row of its `.dock` grid */
  card?: boolean;
  children: ReactNode;
}) {
  // always called (hooks cannot be conditional); the key is only written when a person clicks and `stateKey` is set
  const [kept, setKept] = useUiState<boolean>(stateKey ?? "collapsible.unkeyed", false);
  const isOpen = stateKey ? kept : Boolean(open);
  const toggleTo = stateKey ? setKept : (setOpen ?? (() => {}));
  if (card)
    return (
      <section className={`dock-card ${isOpen ? "is-open" : ""}`}>
        <button type="button" className="dock-card-head" aria-expanded={isOpen} title={meta} onClick={() => toggleTo(!isOpen)}>
          {Icon ? <Icon size={20} aria-hidden /> : null}
          <span className="dock-card-title">
            <b>{title}</b>
            {isOpen && meta ? <small>{meta}</small> : null}
          </span>
          {isOpen ? <ChevronUp size={18} aria-hidden /> : <ChevronDown size={18} aria-hidden />}
        </button>
        {isOpen ? <div className="dock-card-body">{children}</div> : null}
      </section>
    );
  return (
    <section className="section">
      <div className="section-heading">
        <div>
          <h2>{title}</h2>
          {meta ? <p>{meta}</p> : null}
        </div>
        <Button variant="secondary" aria-expanded={isOpen} onClick={() => toggleTo(!isOpen)}>
          {isOpen ? "Hide" : "Show"}
        </Button>
      </div>
      {isOpen ? children : null}
    </section>
  );
}

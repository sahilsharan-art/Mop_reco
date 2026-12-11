import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowDownAZ, ArrowDownZA, ChevronRight, Filter, FilterX } from "lucide-react";
import { describeFilter, formatKey, type ColumnFilter } from "../lib/columnFilter";

type Props = {
  /** the column's heading: shown in "Clear Filter From ..." and used as the accessible name */
  title: string;
  kind: "amount" | "text";
  filter: ColumnFilter | undefined;
  /** applies a choice made with OK (null = no filter); a Clear Filter applies at once */
  onChange: (f: ColumnFilter | null) => void;
  /** Sort Smallest to Largest (false) / Largest to Smallest (true); the page's own sort state moves */
  onSort: (desc: boolean) => void;
  /** every key the tick-list can offer (already narrowed by the OTHER columns' filters), see lib/columnFilter valueKey */
  values: string[] | (() => string[]);
};

type NumberKind = "eq" | "gt" | "lt" | "between" | "blank" | "nonblank";
const NUMBER_FILTERS: { kind: NumberKind; label: string }[] = [
  { kind: "eq", label: "Equals…" },
  { kind: "gt", label: "Greater Than…" },
  { kind: "lt", label: "Less Than…" },
  { kind: "between", label: "Between…" },
  { kind: "blank", label: "Blanks (nil amount)" },
  { kind: "nonblank", label: "Non-blanks" },
];

/** An Excel-style column filter: a funnel in the heading that opens Sort / Clear Filter / Number Filters / a searchable tick-list with OK and Cancel. */
export function ColumnFilterMenu({ title, kind, filter, onChange, onSort, values }: Props) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false); // clicking elsewhere is Cancel
    };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);
  const active = filter !== undefined;
  return (
    <span className="cf" ref={box}>
      <button
        type="button"
        className={`cf-btn${active ? " cf-on" : ""}`}
        aria-label={active ? `Filter ${title}: ${describeFilter(filter)}` : `Filter ${title}`}
        aria-expanded={open}
        title={active ? `Filtered: ${describeFilter(filter)}` : `Filter ${title}`}
        onClick={(e) => {
          e.stopPropagation();
          setOpen(!open);
        }}
      >
        <Filter size={13} />
      </button>
      {open ? (
        <Panel
          title={title}
          kind={kind}
          filter={filter}
          values={values}
          onClose={() => setOpen(false)}
          onSort={(d) => (onSort(d), setOpen(false))}
          onApply={(f) => (onChange(f), setOpen(false))}
        />
      ) : null}
    </span>
  );
}

function numberKindOf(filter: ColumnFilter | undefined): NumberKind | null {
  return filter && filter.kind !== "values" ? filter.kind : null;
}

function Panel({ title, kind, filter, values: valuesIn, onClose, onSort, onApply }: {
  title: string;
  kind: "amount" | "text";
  filter: ColumnFilter | undefined;
  values: string[] | (() => string[]);
  onClose: () => void;
  onSort: (desc: boolean) => void;
  onApply: (f: ColumnFilter | null) => void;
}) {
  const amount = kind === "amount";
  // a function is called once, when this menu opens: a grid with a thousand columns never builds the lists of the columns nobody opened
  const [snapshot] = useState<string[] | null>(() => (typeof valuesIn === "function" ? valuesIn() : null));
  const values = snapshot ?? (valuesIn as string[]);
  const menu = useRef<HTMLDivElement>(null);
  // a menu that would run off the right edge of the window opens leftwards instead
  useLayoutEffect(() => {
    const m = menu.current;
    if (m && m.getBoundingClientRect().right > window.innerWidth - 8) m.classList.add("cf-right");
  }, []);

  // the draft: nothing here changes the table until OK
  const [tick, setTick] = useState<Set<string>>(() => new Set(filter?.kind === "values" ? filter.values : values));
  const [nf, setNf] = useState<NumberKind | null>(numberKindOf(filter));
  const [a, setA] = useState(filter && "n" in filter ? String(filter.n) : "");
  const [b, setB] = useState(filter?.kind === "between" ? String(filter.n2) : "");
  const [nfOpen, setNfOpen] = useState(numberKindOf(filter) !== null);
  const [find, setFind] = useState("");

  const shown = useMemo(() => values.filter((v) => !find.trim() || formatKey(v).toLowerCase().includes(find.trim().toLowerCase())), [values, find]);
  const listActive = nf === null; // a number filter replaces the tick-list, as in Excel
  const allShownTicked = listActive && shown.length > 0 && shown.every((v) => tick.has(v));
  const num = (t: string) => (t.trim() === "" ? NaN : Number(t.replace(/,/g, "")));

  const built: ColumnFilter | null | "invalid" = (() => {
    if (nf === "blank" || nf === "nonblank") return { kind: nf };
    if (nf === "eq" || nf === "gt" || nf === "lt") return Number.isFinite(num(a)) ? { kind: nf, n: num(a) } : "invalid";
    if (nf === "between") return Number.isFinite(num(a)) && Number.isFinite(num(b)) ? { kind: "between", n: num(a), n2: num(b) } : "invalid";
    if (!values.length || values.every((v) => tick.has(v))) return null; // every value ticked = no filter, as in Excel
    return { kind: "values", values: [...tick].filter((v) => values.includes(v)) };
  })();
  const okDisabled = built === "invalid" || (listActive && tick.size === 0);
  const choose = (next: Set<string>) => (setNf(null), setTick(next)); // choosing from the list replaces a number filter

  return (
    <div className="cf-menu" ref={menu} role="dialog" aria-label={`Filter ${title}`} onClick={(e) => e.stopPropagation()}>
      <button type="button" className="cf-item" onClick={() => onSort(false)}>
        <ArrowDownAZ size={16} /> {amount ? "Sort Smallest to Largest" : "Sort A to Z"}
      </button>
      <button type="button" className="cf-item" onClick={() => onSort(true)}>
        <ArrowDownZA size={16} /> {amount ? "Sort Largest to Smallest" : "Sort Z to A"}
      </button>
      <div className="cf-rule" />
      <button type="button" className="cf-item" disabled={!filter} onClick={() => onApply(null)}>
        <FilterX size={16} /> Clear Filter From “{title}”
      </button>
      {amount ? (
        <>
          <button type="button" className={`cf-item cf-sub${nfOpen ? " cf-sub-open" : ""}`} aria-expanded={nfOpen} onClick={() => setNfOpen(!nfOpen)}>
            <span className="cf-ico" /> Number Filters <ChevronRight size={14} className="cf-chev" />
          </button>
          {nfOpen ? (
            <div className="cf-nested">
              {NUMBER_FILTERS.map((f) => (
                <div key={f.kind}>
                  <label className="cf-opt">
                    <input type="radio" name="cf-number" checked={nf === f.kind} onChange={() => setNf(f.kind)} /> {f.label}
                  </label>
                  {nf === f.kind && (f.kind === "eq" || f.kind === "gt" || f.kind === "lt" || f.kind === "between") ? (
                    <div className="cf-inputs">
                      <input className="cf-num" inputMode="decimal" aria-label={`${f.label} value`} placeholder="amount" autoFocus value={a} onChange={(e) => setA(e.target.value)} />
                      {f.kind === "between" ? (
                        <>
                          <span>and</span>
                          <input className="cf-num" inputMode="decimal" aria-label="Between: upper value" placeholder="amount" value={b} onChange={(e) => setB(e.target.value)} />
                        </>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              ))}
            </div>
          ) : null}
        </>
      ) : null}
      <input className="cf-search" aria-label="Search the list" placeholder="Search" value={find} onChange={(e) => setFind(e.target.value)} />
      <div className="cf-list" role="group" aria-label={`Values of ${title}`}>
        <label className="cf-opt cf-all">
          <input
            type="checkbox"
            checked={allShownTicked}
            onChange={() => {
              const next = new Set(listActive ? tick : []);
              for (const v of shown) allShownTicked ? next.delete(v) : next.add(v);
              choose(next);
            }}
          />{" "}
          (Select All{find.trim() ? " Search Results" : ""})
        </label>
        {shown.map((v) => (
          <label className="cf-opt" key={v}>
            <input
              type="checkbox"
              checked={listActive && tick.has(v)}
              onChange={() => {
                const next = new Set(listActive ? tick : []);
                if (next.has(v)) next.delete(v);
                else next.add(v);
                choose(next);
              }}
            />{" "}
            {formatKey(v)}
          </label>
        ))}
        {!shown.length ? <p className="muted cf-none">No match.</p> : null}
      </div>
      <div className="cf-foot">
        <button type="button" className="cf-ok" disabled={okDisabled} onClick={() => built !== "invalid" && onApply(built)}>
          OK
        </button>
        <button type="button" className="cf-cancel" onClick={onClose}>
          Cancel
        </button>
      </div>
    </div>
  );
}

import { useState } from "react";
import { useSuspenseQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Undo2, History, Download } from "lucide-react";
import { toast } from "sonner";
import {
  api,
  download,
  params,
  screenQuery,
  type Row,
  type TableData,
} from "../../lib/api";
import { cmsPath } from "../../lib/paths";
import { Button, Modal } from "../ui";
import { DataTable } from "../DataTable";
import { CmsStoreView } from "./CmsStoreView";
import { CmsDayView } from "./CmsDayView";
import type { Level } from "../Drill";
import { ReviewAction } from "../ReviewAction";
import { useWorkspace } from "../Workspace";
import { useUiState, pickAllowed } from "../../lib/uiState";
import type { ColumnFilters } from "../../lib/columnFilter";
// the page tabs; a remembered tab that is not one of these is dropped on read
const CMS_TABS = ["by store", "date wise", "wide grid", "override history", "controls", "remarks"];

export function CmsPage() {
  const { filter } = useWorkspace();
  const qc = useQueryClient();
  const done = () => qc.invalidateQueries();
  const { data } = useSuspenseQuery(screenQuery(cmsPath(filter)));
  const table = data as TableData & { overrides: Row[]; controls: Row[] };
  const [storedTab, setTab] = useUiState<string>("cms.tab", CMS_TABS[0]);
  const tab = pickAllowed(storedTab, CMS_TABS, CMS_TABS[0]);
  // the wide grid's column filters, kept across page switches under a key of their own (the by-store table has "cms.stores.filters")
  const [wideFilters, setWideFilters] = useUiState<ColumnFilters>("cms.wide.filters", {});
  const [create, setCreate] = useState(false);
  const [exporting, setExporting] = useState(false); // the full-period workbook takes some seconds to build
  const [reverse, setReverse] = useState<Row | null>(null);
  const rows =
    tab === "wide grid"
      ? table.rows
      : tab === "override history"
        ? table.overrides
        : table.controls;
  return (
    <>
      <div className="section-heading">
        <div>
          <h2>CMS deposit chain</h2>
          <p>
            Computed bank figures are retained beside overrides. Carry-forward
            is rebuilt across the full chain.
          </p>
        </div>
        <div className="section-actions">
          <Button
            variant="secondary"
            disabled={exporting}
            onClick={() => {
              setExporting(true);
              download(`/cms/export?${params(filter)}`)
                .catch((e) => toast.error(String(e.message ?? e)))
                .finally(() => setExporting(false));
            }}
          >
            <Download size={16} />
            {exporting ? "Preparing the workbook…" : "Export to Excel"}
          </Button>
          <Button onClick={() => setCreate(true)}>
            <Plus size={16} />
            Enter override
          </Button>
        </div>
      </div>
      <div className="segmented">
        {CMS_TABS.map(
          (t) => (
            <Button
              key={t}
              variant={tab === t ? "primary" : "secondary"}
              onClick={() => setTab(t)}
            >
              {t.toUpperCase()}
            </Button>
          ),
        )}
      </div>
      {tab === "remarks" ? (
        <CmsRemarks />
      ) : tab === "by store" ? (
        <CmsStoreView />
      ) : tab === "date wise" ? (
        <CmsDayView />
      ) : (
        <DataTable
          rows={rows ?? []}
          columns={Object.keys(rows?.[0] ?? {})}
          caption={tab}
          rupees={tab === "wide grid"}
          columnFilters={tab === "wide grid" ? wideFilters : undefined}
          onColumnFiltersChange={tab === "wide grid" ? setWideFilters : undefined}
          drillFor={tab === "override history" || tab === "controls" ? undefined : cmsDrill(filter)}
          actions={
            tab === "override history"
              ? (r) => (
                  <Button
                    variant="icon"
                    disabled={r["status"] !== "active"}
                    aria-label={`Revert override ${r["id"]}`}
                    onClick={() => setReverse(r)}
                  >
                    <Undo2 size={16} />
                  </Button>
                )
              : undefined
          }
        />
      )}
      {create ? <CmsDialog close={() => setCreate(false)} done={done} /> : null}
      {reverse ? (
        <ReviewAction
          title="Revert CMS override"
          path={`/cms/overrides/${reverse["id"]}/revert`}
          details={{
            ...reverse,
            result: "Restore computed bank figure; retain override history.",
          }}
          close={() => setReverse(null)}
          done={done}
        />
      ) : null}
    </>
  );
}
function CmsDialog({
  close,
  done,
}: {
  close: () => void;
  done: () => Promise<unknown>;
}) {
  const { filter, bootstrap } = useWorkspace();
  const [form, setForm] = useState({
    store: filter.store,
    deposit_date: filter.date_from,
    column: "same_day",
    amount: "",
    reason: "",
  });
  const [preview, setPreview] = useState<Row | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const input = {
    run_id: Number(filter.run_id),
    date_from: filter.date_from,
    date_to: filter.date_to,
    rows: [{ ...form, amount: form.amount ? Number(form.amount) : null }],
    confirmed,
  };
  function update(k: string, v: string) {
    setForm({ ...form, [k]: v });
    setPreview(null);
    setConfirmed(false);
  }
  async function submit(apply = false) {
    setBusy(true);
    try {
      const result = await api<Row>(
        `/cms/overrides/${apply ? "apply" : "preview"}`,
        { method: "POST", body: JSON.stringify(input) },
      );
      if (apply) {
        await done();
        toast.success("Override recorded; computed amount retained.");
        close();
      } else setPreview(result);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Override failed.");
      setPreview(null);
    } finally {
      setBusy(false);
    }
  }
  const rejected = (preview?.["rejected"] ?? []) as Row[];
  const accepted = (preview?.["accepted"] ?? []) as Row[];
  return (
    <Modal title="Review CMS override" onClose={close}>
      <label>
        Store
        <select
          value={form.store}
          onChange={(e) => update("store", e.target.value)}
        >
          <option value="">Select store</option>
          {bootstrap.stores.map((s) => (
            <option key={s}>{s}</option>
          ))}
        </select>
      </label>
      <label>
        Deposit date
        <input
          type="date"
          value={form.deposit_date}
          onChange={(e) => update("deposit_date", e.target.value)}
        />
      </label>
      <label>
        Bank credit column
        <select
          value={form.column}
          onChange={(e) => update("column", e.target.value)}
        >
          <option value="same_day">Same day</option>
          <option value="next_day">Next day</option>
        </select>
      </label>
      <label>
        Override amount
        <input
          type="number"
          step="0.01"
          value={form.amount}
          onChange={(e) => update("amount", e.target.value)}
        />
      </label>
      <label>
        Reason
        <textarea
          value={form.reason}
          onChange={(e) => update("reason", e.target.value)}
        />
      </label>
      {preview ? (
        <>
          <DataTable
            rows={[...accepted, ...rejected]}
            columns={Object.keys(accepted[0] ?? rejected[0] ?? {})}
            caption="override preview"
          />
          {rejected.length ? (
            <div className="alert alert-danger">
              Resolve all rejected rows; no override can be applied.
            </div>
          ) : (
            <label className="check-label">
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(e) => setConfirmed(e.target.checked)}
              />
              Replace the effective value and recompute the full carry-forward
              chain.
            </label>
          )}
        </>
      ) : null}
      <div className="modal-footer">
        <Button variant="secondary" onClick={close}>
          Cancel
        </Button>
        <Button
          variant="secondary"
          busy={busy}
          disabled={!form.store || !form.reason.trim() || !form.amount}
          onClick={() => submit()}
        >
          Preview override
        </Button>
        <Button
          busy={busy}
          disabled={!confirmed || !!rejected.length || !accepted.length}
          onClick={() => submit(true)}
        >
          Confirm override
        </Button>
      </div>
    </Modal>
  );
}

function CmsRemarks() {
  const { filter } = useWorkspace();
  const qc = useQueryClient();
  const { data } = useSuspenseQuery(
    screenQuery(`/cms/remarks?${params(filter)}`),
  );
  const [create, setCreate] = useState(false);
  const [history, setHistory] = useState<Row[] | null>(null);
  const rows = (data as TableData).rows;
  return (
    <>
      <div className="section-heading">
        <h2>Period remarks</h2>
        <Button onClick={() => setCreate(true)}>
          <Plus size={16} />
          Add remark
        </Button>
      </div>
      <DataTable
        rows={rows}
        columns={["store", "remark", "remark_by", "remark_at"]}
        caption="CMS remarks"
        actions={(r) => (
          <Button
            variant="icon"
            aria-label={`CMS remark history ${r["store"]}`}
            onClick={() =>
              api<Row[]>(
                `/cms/remarks/history?${params(filter)}&store=${encodeURIComponent(String(r["store"]))}`,
              )
                .then(setHistory)
                .catch((e) => toast.error(String(e)))
            }
          >
            <History size={16} />
          </Button>
        )}
      />
      {create ? (
        <CmsRemarkDialog
          close={() => setCreate(false)}
          done={() => qc.invalidateQueries()}
        />
      ) : null}
      {history ? (
        <Modal title="CMS remark history" onClose={() => setHistory(null)}>
          <DataTable
            rows={history}
            columns={["When", "By", "Remark"]}
            caption="remark history"
          />
        </Modal>
      ) : null}
    </>
  );
}
function CmsRemarkDialog({
  close,
  done,
}: {
  close: () => void;
  done: () => Promise<unknown>;
}) {
  const { filter, bootstrap } = useWorkspace();
  const [store, setStore] = useState(filter.store || bootstrap.stores[0] || "");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  async function save() {
    setBusy(true);
    try {
      await api(`/cms/remarks?${params(filter)}`, {
        method: "POST",
        body: JSON.stringify({ store, reason }),
      });
      await done();
      toast.success("CMS remark saved with history.");
      close();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "CMS remark failed.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title="Add CMS period remark" onClose={close}>
      <label>
        Store
        <select value={store} onChange={(e) => setStore(e.target.value)}>
          {bootstrap.stores.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>
      </label>
      <p className="muted">
        {filter.date_from} – {filter.date_to}
      </p>
      <label>
        Remark
        <textarea value={reason} onChange={(e) => setReason(e.target.value)} />
      </label>
      <div className="modal-footer">
        <Button variant="secondary" onClick={close}>
          Cancel
        </Button>
        <Button busy={busy} disabled={!store || !reason.trim()} onClick={save}>
          Save remark
        </Button>
      </div>
    </Modal>
  );
}

/** CMS Reco blocks are wide: one "dd/mm Deposit", "dd/mm CMS (same day)", "dd/mm CMS (next day)" column per date. A deposit opens that store's
 * PTC deposit vouchers of the day; a CMS figure opens the agency slips credited on the deposit day (same day) or the day after (next day). */
function cmsDrill(filter: { date_from: string; date_to: string }) {
  return (key: string, row: Record<string, unknown>): Level | null => {
    const m = /^(\d\d)\/(\d\d) (Deposit|CMS \(same day\)|CMS \(next day\))$/.exec(key);
    const store = row["STORE NAME"];
    if (!m || !store) return null;
    const first = Number((filter.date_from || "2026-01-01").slice(0, 4));
    const last = Number((filter.date_to || filter.date_from || "2026-12-31").slice(0, 4));
    let iso = "";
    for (let y = first; y <= last && !iso; y++) {
      const d = `${y}-${m[2]}-${m[1]}`;
      if ((!filter.date_from || d >= filter.date_from) && (!filter.date_to || d <= filter.date_to)) iso = d;
    }
    if (!iso) return null;
    if (m[3] === "Deposit") return { kind: "panel", panel: "vouchers", query: { store: String(store), kind: "deposit", date_from: iso, date_to: iso }, crumb: `${store} · ${m[1]}/${m[2]}` };
    return { kind: "panel", panel: "slips", query: { store: String(store), date_from: iso, date_to: iso, lag: m[3] === "CMS (same day)" ? "0" : "1" }, crumb: `${store} · ${m[1]}/${m[2]}` };
  };
}

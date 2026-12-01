import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, money, type Row } from "../../lib/api";
import { Button, Pill } from "../ui";
import { Grid } from "./shared";

const n0 = (v: unknown) => Number(v ?? 0).toLocaleString("en-IN");

type RefundCheck = {
  token: string; file: string; read: { file: string; rows: number }[]; recorded: number; ready: number; ready_value: number; held: number;
  noted: Row[]; held_rows: Row[];
};
type StoreMasterCheck = {
  token: string | null; file: string; ok: boolean; errors: string[]; warnings: string[]; mode?: string; header_row?: number; saveable?: boolean; already?: boolean;
  merge?: { applied: number; not_in_master: string[]; closed: string[] };
  summary?: { stores: number; clusters: number; regions: string[]; per_region: Row[]; per_cluster: Row[]; closed: string[]; no_region: string[]; no_cluster: string[]; clusters_in_several_regions: Record<string, string[]> };
  diff?: { added: string[]; removed: string[]; renamed: Row[]; cluster_region_changed: number; unchanged: number };
  rule_errors?: string[]; rule_warnings?: string[];
};

/** The two uploads that are not month files: the Customer Refund workbook and the store master with Cluster and Region (CLAUDE.md 6.45 / 6.46).
 * Each is checked first (a preview; nothing is recorded), and only the confirm button records anything. */
export function SpecialUploads() {
  return (
    <>
      <RefundUpload />
      <StoreMasterUpload />
    </>
  );
}

function RefundUpload() {
  const qc = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [check, setCheck] = useState<RefundCheck | null>(null);
  const [busy, setBusy] = useState<"" | "check" | "record">("");
  const [error, setError] = useState("");
  const reset = () => { setFile(null); setCheck(null); setError(""); };
  async function run() {
    if (!file) return;
    setBusy("check"); setError(""); setCheck(null);
    try {
      const body = new FormData();
      body.set("file", file);
      setCheck(await api<RefundCheck>("/uploads/refunds/check", { method: "POST", body }));
      await qc.invalidateQueries({ queryKey: ["uploads"] });
    } catch (e) { setError(e instanceof Error ? e.message : "The workbook could not be checked."); }
    finally { setBusy(""); }
  }
  async function record() {
    if (!check) return;
    setBusy("record"); setError("");
    try {
      const r = await api<{ recorded: number; value: number; held: number }>("/uploads/refunds/record", { method: "POST", body: JSON.stringify({ token: check.token }) });
      toast.success(`${n0(r.recorded)} customer refund(s) recorded (${money(r.value)}); they leave Exception transactions.`);
      reset();
      await qc.invalidateQueries();
    } catch (e) { setError(e instanceof Error ? e.message : "Nothing was recorded."); }
    finally { setBusy(""); }
  }
  return (
    <section className="section" id="refund-upload">
      <div className="section-heading">
        <div>
          <h2>Customer refunds</h2>
          <p>
            Upload the finance team&apos;s Customer Refund workbook (.xlsx). It is read by column name (Transaction No, Zoho ID, Name, Store Code, Tran Date, Process Date, Amt; Bill No and
            Remarks when present). Bank details in the workbook are never read. Every line is judged by the ordinary refund rules; only the lines that pass are recorded, after you confirm,
            all in one step.
          </p>
        </div>
      </div>
      <div className="upload-form-row">
        <label className="upload-drop">
          <span>{file ? file.name : "Choose the Customer Refund workbook (.xlsx)"}</span>
          <input type="file" accept=".xlsx" aria-label="Customer Refund workbook" onChange={(e) => { setFile(e.target.files?.[0] ?? null); setCheck(null); setError(""); }} />
        </label>
        <Button busy={busy === "check"} disabled={!file || !!busy} onClick={run}>Check the workbook</Button>
        {file || check ? <Button variant="secondary" onClick={reset}>Cancel</Button> : null}
      </div>
      {error ? <div className="notice notice-error" role="alert"><strong>{error}</strong></div> : null}
      {check ? (
        <div>
          <p>
            <b>{n0(check.recorded)} already recorded</b> · <b>{n0(check.ready)} ready to record — {money(check.ready_value)}</b> · <b>{n0(check.held)} held</b> (nothing is recorded for a held line).
          </p>
          <p className="muted">Read: {check.read.map((f) => `${f.file} (${n0(f.rows)} lines)`).join("; ")}.</p>
          {check.noted.length ? (
            <>
              <p className="muted">{n0(check.noted.length)} of the lines to record carry a note that is written into the exception&apos;s remark:</p>
              <Grid columns={[{ key: "file_row" }, { key: "transaction_no" }, { key: "store_code" }, { key: "store_used" }, { key: "zoho_no" }, { key: "notes" }, { key: "extra_remark" }]} rows={check.noted} rowKey={(r, i) => `n${i}${r["file_row"]}`} />
            </>
          ) : null}
          {check.held_rows.length ? (
            <>
              <p className="muted">Held lines, with the reason:</p>
              <Grid columns={[{ key: "file_row" }, { key: "transaction_no" }, { key: "store_code" }, { key: "zoho_no" }, { key: "customer_name" }, { key: "amount_file", title: "Amount in file" }, { key: "txn_amount", title: "Transaction amount" }, { key: "why" }]} rows={check.held_rows} rowKey={(r, i) => `h${i}${r["file_row"]}`} />
            </>
          ) : null}
          <div className="toolbar-actions">
            <Button busy={busy === "record"} disabled={!check.ready || !!busy} onClick={record}>Record {n0(check.ready)} refunds</Button>
          </div>
        </div>
      ) : null}
    </section>
  );
}

function StoreMasterUpload() {
  const qc = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [check, setCheck] = useState<StoreMasterCheck | null>(null);
  const [ack, setAck] = useState(false);
  const [busy, setBusy] = useState<"" | "check" | "save">("");
  const [error, setError] = useState("");
  const reset = () => { setFile(null); setCheck(null); setError(""); setAck(false); };
  async function run() {
    if (!file) return;
    setBusy("check"); setError(""); setCheck(null); setAck(false);
    try {
      const body = new FormData();
      body.set("file", file);
      setCheck(await api<StoreMasterCheck>("/uploads/store-master/check", { method: "POST", body }));
    } catch (e) { setError(e instanceof Error ? e.message : "The file could not be checked."); }
    finally { setBusy(""); }
  }
  async function save() {
    if (!check?.token) return;
    setBusy("save"); setError("");
    try {
      const r = await api<{ version: number; created: boolean; stores: number; regions: number }>("/uploads/store-master/save", { method: "POST", body: JSON.stringify({ token: check.token, confirm_removed: ack }) });
      toast.success(r.created ? `Store master saved as version #${r.version}: ${n0(r.stores)} stores in ${r.regions} regions.` : "No change: this file matches the store master already stored.");
      reset();
      await qc.invalidateQueries();                       // the Region / Cluster filter and every screen read the new master
    } catch (e) { setError(e instanceof Error ? e.message : "Nothing was saved."); }
    finally { setBusy(""); }
  }
  const info = check?.summary;
  const diff = check?.diff;
  const needTick = !!diff?.removed.length;
  return (
    <section className="section" id="store-master-upload">
      <div className="section-heading">
        <div>
          <h2>Store master (Cluster and Region)</h2>
          <p>
            Upload the store master with Cluster and Region (.xlsx or .csv). It needs Store Code, Cluster and Region; a site-name column is optional — without it the file is applied onto the
            stored store master by Store Code, and a stored store the file does not list is marked Closed. It is saved as a NEW version; the current one is kept and can be restored on the
            Masters screen.
          </p>
        </div>
      </div>
      <div className="upload-form-row">
        <label className="upload-drop">
          <span>{file ? file.name : "Choose the store master workbook (.xlsx / .csv)"}</span>
          <input type="file" accept=".xlsx,.csv" aria-label="Store master workbook" onChange={(e) => { setFile(e.target.files?.[0] ?? null); setCheck(null); setError(""); }} />
        </label>
        <Button busy={busy === "check"} disabled={!file || !!busy} onClick={run}>Check the file</Button>
        {file || check ? <Button variant="secondary" onClick={reset}>Cancel</Button> : null}
      </div>
      {error ? <div className="notice notice-error" role="alert"><strong>{error}</strong></div> : null}
      {check && !check.ok ? (
        <div className="notice notice-error" role="alert">
          <strong>Rejected — nothing was saved. Fix the file and upload it again.</strong>
          <span>{check.errors.slice(0, 25).join(" · ")}</span>
        </div>
      ) : null}
      {check?.ok && info && diff ? (
        <div>
          {check.warnings.map((w, i) => <p key={i} className="muted">Note: {w}</p>)}
          {check.merge ? (
            <div className="notice notice-info">
              <strong>This file is read as the list of your ACTIVE stores.</strong>
              <span>
                It has no site-name column, so it is applied onto the stored store master by Store Code ({n0(check.merge.applied)} stores matched). A store of the master that is not in the
                file is marked Closed. No store is added or removed.
              </span>
            </div>
          ) : null}
          {check.merge?.not_in_master.length ? (
            <div className="notice notice-warning">
              <strong>{check.merge.not_in_master.length} store code(s) in your file are not in the store master</strong>
              <span>{check.merge.not_in_master.slice(0, 40).join(", ")}{check.merge.not_in_master.length > 40 ? " …" : ""}. Add them on the Masters screen first, then upload again.</span>
            </div>
          ) : null}
          {check.merge?.closed.length ? (
            <div className="notice notice-warning">
              <strong>{check.merge.closed.length} store(s) of the store master are not in your file, so they will be marked CLOSED</strong>
              <span>{check.merge.closed.slice(0, 40).join(", ")}{check.merge.closed.length > 40 ? " …" : ""}. When one opens again, upload the updated store master that lists it.</span>
            </div>
          ) : null}
          {check.already ? (
            <div className="notice notice-info"><strong>This file is ALREADY saved as the store master — there is nothing to save.</strong></div>
          ) : (
            <div className="notice notice-warning"><strong>Preview only — nothing is saved yet.</strong><span>Check the numbers below, then press Save as the new store master.</span></div>
          )}
          <p>
            <b>{n0(info.stores)} stores · {info.regions.length} regions · {n0(info.clusters)} clusters</b> (header on row {check.header_row} of &lsquo;{check.file}&rsquo;)
          </p>
          <p className="muted">Regions: {info.regions.join(", ")}</p>
          <Grid columns={[{ key: "region", title: "Region" }, { key: "clusters", title: "Clusters" }, { key: "stores", title: "Stores" }]} rows={info.per_region} rowKey={(r, i) => `r${i}${r["region"]}`} />
          {info.no_region.length || info.no_cluster.length ? (
            <p className="muted">{info.no_region.length} store(s) have no region and {info.no_cluster.length} have no cluster. They are kept and shown as Unassigned — never guessed into a region.</p>
          ) : null}
          {Object.keys(info.clusters_in_several_regions).length ? (
            <p className="muted">A cluster name sits under more than one region: {Object.entries(info.clusters_in_several_regions).slice(0, 8).map(([c, r]) => `${c} (${r.join(", ")})`).join("; ")}. Choose the region first to tell them apart.</p>
          ) : null}
          <p>
            <b>Compared with the current store master:</b> {diff.added.length} new, {diff.removed.length} left out, {diff.cluster_region_changed} with a changed cluster / region, {diff.renamed.length} renamed, {diff.unchanged} unchanged.
          </p>
          {diff.removed.length ? (
            <div className="notice notice-error">
              <strong>{diff.removed.length} store(s) of the current master are NOT in this file and would be removed</strong>
              <span>{diff.removed.slice(0, 40).join(", ")}{diff.removed.length > 40 ? " …" : ""}</span>
              <label>
                <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} /> I understand these {diff.removed.length} store(s) will no longer be in the store master (the old version is kept and can be restored).
              </label>
            </div>
          ) : null}
          {check.rule_warnings?.map((w, i) => <p key={i} className="muted">Note: {w}</p>)}
          {check.rule_errors?.length ? (
            <div className="notice notice-error" role="alert"><strong>The store master rules refuse this file:</strong><span>{check.rule_errors.join("; ")}</span></div>
          ) : null}
          {check.saveable ? (
            <div className="toolbar-actions">
              <Button busy={busy === "save"} disabled={!!busy || (needTick && !ack)} onClick={save}>Save as the new store master</Button>
              <Pill tone="neutral">The signed-in person is recorded as who saved it</Pill>
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

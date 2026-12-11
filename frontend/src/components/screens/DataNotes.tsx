import { useQuery } from "@tanstack/react-query";
import { Info } from "lucide-react";
import { apiQuery, money, params, type Row, type Summary } from "../../lib/api";
import { screenPath } from "../../lib/paths";
import { useWorkspace } from "../Workspace";
import { useUiState } from "../../lib/uiState";
import { Skeleton } from "../ui";
import { Collapsible, Grid } from "./shared";

const n0 = (v: unknown) => Number(v ?? 0).toLocaleString("en-IN");
type Controls = { controls: { key: string; what: string; holds: boolean; detail: string }[]; notes: string[]; unresolved_pickups: Row[] };

/** The controls in full and what the run noted about its own data. It used to be the third card on Summary; it lives on Masters now (2026-12-05).
 * A failing control is still loud on every screen (the notices banner) and a failing matrix control still shows on Summary. */
export function DataNotes() {
  const { filter } = useWorkspace();
  const [open] = useUiState<boolean>("masters.section.dataNotes", false);
  const { data: c } = useQuery(apiQuery<Controls>(`/summary/controls?${params(filter)}`, open));
  // the provisional-UPI figures come from the Summary read (the same cached request the Summary screen makes), asked for only while this card is open
  const { data: summary } = useQuery(apiQuery<Summary>(screenPath("summary", filter), open));
  const provisional = Number(summary?.matrix["provisional_upi_bills"] ?? 0);
  const failing = c?.controls.filter((x) => !x.holds).length ?? 0;
  return (
    <>
      <Collapsible card icon={Info} title={failing ? `Data notes — ${failing} control${failing === 1 ? "" : "s"} failing` : "Data notes"} meta="The controls in full, and what the run noted about its own data" stateKey="masters.section.dataNotes">
        {!c ? (
          <Skeleton rows={4} height={18} label="Reading the controls" />
        ) : (
          <>
            <Grid
              columns={[
                { key: "key", title: "" },
                { key: "what", title: "Control" },
                { key: "holds", title: "Result", cell: (r) => (r["holds"] ? "HOLDS" : <b className="stmt-bad">FAILS</b>) },
                { key: "detail", title: "Detail" },
              ]}
              rows={c.controls}
              rowKey={(r) => String(r["key"])}
              tone={(r) => (r["holds"] ? undefined : "danger")}
              empty="This run has no stored controls; re-run to produce them."
            />
            {c.notes.map((n, i) => (
              <p key={i} className="muted">
                {n}
              </p>
            ))}
            {provisional > 0 ? (
              <p className="muted">
                <b>Provisional UPI.</b> {money(summary?.matrix["provisional_upi_amount"])} of UPI sale ({n0(provisional)} open bills) is provisional: those bills have no matched transaction
                yet and reclassify on match. It is already counted inside UPI, Total digital and Total sale.
              </p>
            ) : null}
            {c.unresolved_pickups.length ? (
              <>
                <h3 className="muted">Pickup codes that do not resolve to a store</h3>
                <Grid columns={[{ key: "PICKUPPOINTCODE", title: "Pickup code" }, { key: "TYPE", title: "Type" }, { key: "rows" }, { key: "value" }]} rows={c.unresolved_pickups} rowKey={(r, i) => `${r["PICKUPPOINTCODE"]}-${i}`} />
              </>
            ) : null}
          </>
        )}
      </Collapsible>
    </>
  );
}

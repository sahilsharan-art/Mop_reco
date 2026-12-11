import type React from "react";
import { useState, useMemo } from "react";
import { useSuspenseQuery, useQueryClient } from "@tanstack/react-query";
import {
  Search,
  ArrowUpDown,
  ChevronLeft,
  ChevronRight,
  Download,
  MoreHorizontal,
  CheckCircle2,
  AlertTriangle,
  Wallet,
  TrendingUp,
  ShieldCheck,
  Save,
  Plus,
  UploadCloud,
  Sparkles,
} from "lucide-react";
import {
  AreaChart,
  Area,
  XAxis,
  YAxis,
  Tooltip,
  ResponsiveContainer,
  CartesianGrid,
} from "recharts";
import { toast } from "sonner";
import {
  screenQuery,
  params,
  display,
  money,
  api,
  download,
  type TableData,
  type Summary,
  type Row,
  type MatrixColumn,
} from "../../lib/api";
import { useWorkspace } from "../Workspace";
import { Button, Modal, Pill } from "../ui";
import { label, type ScreenKind } from "../table-utils";
import { SCREEN_KEYS } from "../../lib/screens";
import { ScreenPicker } from "./ScreenPicker";
export function CreateUser({
  close,
  refresh,
}: {
  close: () => void;
  refresh: () => Promise<unknown>;
}) {
  const [form, setForm] = useState({
    username: "",
    display_name: "",
    password: "",
    role: "user",
    email: "",
  });
  const [screens, setScreens] = useState<string[]>([...SCREEN_KEYS]);
  const [busy, setBusy] = useState(false);
  async function save() {
    setBusy(true);
    try {
      // every box ticked = no restriction stored (the person follows any screen added later)
      const all = screens.length === SCREEN_KEYS.length;
      await api("/users", { method: "POST", body: JSON.stringify({ ...form, screens: form.role === "admin" || all ? null : screens }) });
      toast.success("User created. They sign in with their email and this one-time password, then choose their own.");
      await refresh();
      close();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Creation failed.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title="Add user" onClose={close}>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <label>
          Email address (this is their username)
          <input
            type="email"
            autoComplete="off"
            required
            placeholder="name@citykartstores.com"
            value={form.username}
            onChange={(e) => setForm({ ...form, username: e.target.value })}
          />
        </label>
        <label>
          Full name
          <input
            autoComplete="off"
            required
            value={form.display_name}
            onChange={(e) => setForm({ ...form, display_name: e.target.value })}
          />
        </label>
        <label>
          One-time password (they must change it at first sign-in)
          <input
            type="password"
            autoComplete="new-password"
            required
            value={form.password}
            onChange={(e) => setForm({ ...form, password: e.target.value })}
          />
        </label>
        <label>
          Role
          <select
            value={form.role}
            onChange={(e) => setForm({ ...form, role: e.target.value })}
          >
            <option value="user">Operator - can change things</option>
            <option value="viewer">Viewer - look only, changes nothing</option>
            <option value="admin">Administrator - everything, including Users</option>
          </select>
        </label>
        {form.role === "admin" ? null : <ScreenPicker value={screens} onChange={setScreens} />}
        <div className="modal-footer">
          <Button variant="secondary" type="button" onClick={close}>
            Cancel
          </Button>
          <Button type="submit" busy={busy}>
            Create user
          </Button>
        </div>
      </form>
    </Modal>
  );
}

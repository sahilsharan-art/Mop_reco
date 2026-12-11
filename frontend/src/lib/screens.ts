/** The screens a person can be given (CLAUDE.md 6.58). Same names and order as mop_reco/auth.py SCREENS; "users" is never ticked (administrators only). */
export const SCREEN_KEYS = ["summary", "tasks", "cash", "float", "cms", "exceptions", "uploads", "masters", "matching", "refunds", "runs"];
export const SCREEN_LABELS: Record<string, string> = {
  summary: "Summary",
  tasks: "Store Task",
  cash: "Cash Position",
  float: "Float",
  cms: "CMS Review",
  exceptions: "Exceptions",
  uploads: "Upload",
  masters: "Masters",
  matching: "Matching",
  refunds: "Refunds",
  runs: "Runs",
};

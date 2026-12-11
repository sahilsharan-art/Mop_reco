import { createFileRoute, redirect } from "@tanstack/react-router";
import { meQuery, bootstrapQuery, ApiError } from "../lib/api";
import { Workspace } from "../components/Workspace";
import { SCREEN_KEYS } from "../lib/screens";
export const Route = createFileRoute("/_workspace")({
  ssr: false,
  beforeLoad: async ({ context, location }) => {
    try {
      const user = await context.queryClient.ensureQueryData(meQuery);
      if (user.must_change_password) throw redirect({ to: "/login" });
      // A person opens only the screens they are allowed (CLAUDE.md 6.58); anything else goes to their first one.
      const key = location.pathname.split("/")[1] ?? "";
      const allowed = user.screens ?? [];
      if (key && allowed.length && !allowed.includes(key) && SCREEN_KEYS.includes(key))
        throw redirect({ to: `/${allowed[0]}` as never });
    } catch (e) {
      if (e instanceof ApiError && e.status === 401)
        throw redirect({ to: "/login" });
      throw e;
    }
  },
  loader: ({ context }) => context.queryClient.ensureQueryData(bootstrapQuery),
  component: Workspace,
  errorComponent: ({ error }) => (
    <main className="empty-state">
      <h1>Connection unavailable</h1>
      <p>
        {error instanceof Error
          ? error.message
          : "Cannot connect to MOP Reconciliation."}
      </p>
      <a href="/login">Sign in again</a>
    </main>
  ),
  notFoundComponent: () => <p>Page not found.</p>,
});

import { useState } from "react";
import { api } from "../../lib/api";
import { Button } from "../ui";

/**
 * The one-time code emailed to an account's mailbox (2026-12-08). "Send code" asks the server to email it (POST `sendPath`);
 * the person types the six digits it carries. The code is never shown here and never stored in the browser.
 */
export function CodeField({
  sendPath,
  masked,
  code,
  setCode,
}: {
  sendPath: string;
  masked: string;
  code: string;
  setCode: (v: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [sentTo, setSentTo] = useState("");
  const [error, setError] = useState("");
  async function send() {
    setBusy(true);
    setError("");
    try {
      const r = await api<{ sent_to: string }>(sendPath, { method: "POST" });
      setSentTo(r.sent_to);
    } catch (e) {
      setError(e instanceof Error ? e.message : "The code could not be sent.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="code-field">
      <div className="code-field-row">
        <Button variant="secondary" type="button" busy={busy} onClick={send}>
          {sentTo ? "Send a new code" : "Send code"}
        </Button>
        <span className="code-field-note">
          {sentTo
            ? `A code was emailed to ${sentTo}. It works for 10 minutes.`
            : `A code will be emailed to ${masked}.`}
        </span>
      </div>
      <label>
        Code from the email
        <input
          inputMode="numeric"
          autoComplete="one-time-code"
          maxLength={8}
          value={code}
          onChange={(e) => setCode(e.target.value.replace(/\s+/g, ""))}
        />
      </label>
      {error ? (
        <div role="alert" className="alert alert-danger">
          {error}
        </div>
      ) : null}
    </div>
  );
}

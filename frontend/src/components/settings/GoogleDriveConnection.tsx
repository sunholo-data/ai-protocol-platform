"use client";

// Settings → Connected accounts → Google account (Drive, Calendar, Gmail…).
//
// Deliberately thin (Axiom #10, THIN CLIENT / FAT PROTOCOL): the backend owns
// the OAuth flow; this renders its status and two buttons. Every outcome gets a
// visible message (NEVER SILENT): loading, load failure, connect refusals
// (403 unverified email / 503 not configured), the callback's redirect codes
// (?connected / ?connect_error), and a revocation that failed at Google.
// One Google connection covers every product the deployment enables; the
// backend reports each product's state (granted or not), and a missing one
// offers Reconnect next to Disconnect.
//
// Design: docs/design/v6.44.0/google-drive-per-user-oauth.md,
// docs/design/v6.46.0/google-workspace-read-write.md,
// docs/design/v6.46.0/google-per-file-approvals.md (the files list)

import { useCallback, useEffect, useState } from "react";
import { fetchWithAuth } from "@/lib/apiClient";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { GoogleFileChoices } from "./GoogleFileChoices";

const BASE = "/api/proxy/api/integrations/google";
const PERMISSIONS_URL = "https://myaccount.google.com/permissions";

type ConnectionStatus = "not_connected" | "active" | "incomplete" | "revoked";

type ProductState = "active" | "missing_scopes";

type Product = {
  key: string;
  label: string;
  state: ProductState;
};

type StatusResponse = {
  connected: boolean;
  googleEmail: string | null;
  scopes: string[];
  status: ConnectionStatus;
  /** The products this deployment enables, in display order (absent on older backends). */
  products?: Product[];
};

type Notice = { tone: "ok" | "error"; text: string; permissionsLink?: boolean };

// Codes from GET /api/integrations/google/callback → /settings?connect_error=<code>.
const CONNECT_ERRORS: Record<string, string> = {
  access_denied: "You cancelled the Google sign-in, so nothing was connected.",
  email_mismatch:
    "That was a different Google account from the one you're signed in with here. Connect with the same account.",
  not_org_account: "Use your organisation's Google account — personal Google accounts can't be connected.",
  no_product_scopes:
    "None of the Google permissions this app needs were granted. Connect again and leave the permissions ticked.",
  // Older backends sent this code before Calendar and Gmail existed.
  missing_drive_scope:
    "Google Drive access wasn't granted. Connect again and leave the Google Drive permission ticked.",
  excess_scopes:
    "Google granted more access than this app asks for, so nothing was stored and the access was removed. Please connect again.",
  invalid_state: "The sign-in link expired or was already used. Please connect again.",
  invalid_request: "Google didn't return a sign-in result. Please connect again.",
  exchange_failed: "Google didn't complete the sign-in. Please try again in a minute.",
  google_error: "Google reported an error during sign-in. Please try again in a minute.",
  not_configured: "Google isn't set up in this environment yet. Please let an admin know.",
};
const UNKNOWN_CONNECT_ERROR = "Something went wrong connecting Google. Please try again.";

const STATE_MESSAGES: Partial<Record<ConnectionStatus, string>> = {
  incomplete:
    "None of the Google permissions this app needs were granted when you connected. Reconnect and leave them ticked.",
  revoked: "Your Google connection expired or was removed. Reconnect to keep using Google from the assistant.",
};

function initialNotice(connected?: string | null, connectError?: string | null): Notice | null {
  if (connectError) return { tone: "error", text: CONNECT_ERRORS[connectError] ?? UNKNOWN_CONNECT_ERROR };
  if (connected === "google") return { tone: "ok", text: "Your Google account is connected." };
  return null;
}

/**
 * Whether Settings shows the Google section: not where the deployment has
 * Google switched off (it enables no products). A failed status still shows
 * it, so the card can say what went wrong and offer a retry.
 */
export function useGoogleOffered(): boolean {
  const [offered, setOffered] = useState(false);
  useEffect(() => {
    let live = true;
    void (async () => {
      let show = true;
      try {
        const r = await fetchWithAuth(`${BASE}/status`);
        if (r.ok) {
          const status = (await r.json()) as StatusResponse;
          show = status.connected || !status.products || status.products.length > 0;
        }
      } catch {
        /* show the card: it reports the failure */
      }
      if (live) setOffered(show);
    })();
    return () => {
      live = false;
    };
  }, []);
  return offered;
}

export type GoogleDriveConnectionProps = {
  /** `?connected=` from the callback redirect. */
  connected?: string | null;
  /** `?connect_error=` from the callback redirect. */
  connectError?: string | null;
  /** Full-page navigation to Google's consent screen; injectable for tests. */
  navigate?: (url: string) => void;
};

export function GoogleDriveConnection({
  connected,
  connectError,
  navigate = (url) => window.location.assign(url),
}: GoogleDriveConnectionProps) {
  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [busy, setBusy] = useState<"connecting" | "disconnecting" | null>(null);
  const [notice, setNotice] = useState<Notice | null>(() => initialNotice(connected, connectError));
  // Strings: frontend/messages/en/settings.json → GoogleDriveConnection
  const t = useT("GoogleDriveConnection");

  const load = useCallback(async () => {
    setLoadFailed(false);
    try {
      const r = await fetchWithAuth(`${BASE}/status`);
      if (!r.ok) throw new Error(`status ${r.status}`);
      setStatus(await r.json());
    } catch {
      setLoadFailed(true);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const connect = async () => {
    setBusy("connecting");
    setNotice(null);
    try {
      const r = await fetchWithAuth(`${BASE}/connect`);
      const body = await r.json().catch(() => null);
      if (!r.ok || !body?.authUrl) {
        setNotice({ tone: "error", text: body?.detail || "Couldn't start the Google sign-in. Please try again." });
        setBusy(null);
        return;
      }
      navigate(body.authUrl); // stays "Opening Google…" until the browser leaves the page
    } catch {
      setNotice({ tone: "error", text: "Couldn't start the Google sign-in. Check your connection and try again." });
      setBusy(null);
    }
  };

  const disconnect = async () => {
    setBusy("disconnecting");
    setNotice(null);
    try {
      const r = await fetchWithAuth(BASE, { method: "DELETE" });
      if (!r.ok) throw new Error(`status ${r.status}`);
      const body = await r.json();
      setNotice(
        body.googleRevocation === "failed"
          ? {
              tone: "error",
              text: "Disconnected here, but Google didn't confirm the access was removed. Remove this app's access under",
              permissionsLink: true,
            }
          : { tone: "ok", text: "Google disconnected." },
      );
      await load();
    } catch {
      setNotice({ tone: "error", text: "Couldn't disconnect Google. Please try again." });
    } finally {
      setBusy(null);
    }
  };

  return (
    <section className="rounded-lg border p-4" aria-labelledby="google-drive-heading">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <h3 id="google-drive-heading" className="text-sm font-semibold">
            {t("title")}
          </h3>
          <p className="text-xs text-muted-foreground">{t("body")}</p>
        </div>
        <Actions status={status} loadFailed={loadFailed} busy={busy} onConnect={connect} onDisconnect={disconnect} />
      </div>

      <div className="mt-3 text-sm">
        <StatusLine status={status} loadFailed={loadFailed} onRetry={load} />
      </div>

      {status ? <GoogleFileChoices /> : null}

      {notice && (
        <p
          role={notice.tone === "error" ? "alert" : "status"}
          className={`mt-3 text-sm ${notice.tone === "error" ? "text-red-600" : "text-muted-foreground"}`}
        >
          {notice.text}
          {notice.permissionsLink && (
            <>
              {" "}
              <a href={PERMISSIONS_URL} target="_blank" rel="noreferrer" className="underline">
                {t("permissionsLink")}
              </a>
              {t("permissionsLinkEnd")}
            </>
          )}
        </p>
      )}
    </section>
  );
}

function StatusLine({
  status,
  loadFailed,
  onRetry,
}: {
  status: StatusResponse | null;
  loadFailed: boolean;
  onRetry: () => void;
}) {
  const t = useT("GoogleDriveConnection");
  if (loadFailed) {
    return (
      <p role="alert" className="text-red-600">
        {t("loadFailed")}{" "}
        <button type="button" onClick={onRetry} className="underline">
          {t("tryAgain")}
        </button>
      </p>
    );
  }
  if (!status) return <p className="text-muted-foreground">{t("checking")}</p>;
  if (status.status === "active") {
    return (
      <>
        <p>
          {t("connectedAs")} <span className="font-medium">{status.googleEmail}</span>
        </p>
        <ProductList products={status.products ?? []} />
      </>
    );
  }
  const message = STATE_MESSAGES[status.status];
  if (message) return <p className="text-amber-600">{message}</p>;
  return <p className="text-muted-foreground">{t("notConnected")}</p>;
}

function ProductList({ products }: { products: Product[] }) {
  const t = useT("GoogleDriveConnection");
  if (products.length === 0) return null;
  return (
    <ul aria-label={t("productsLabel")} className="mt-2 space-y-1">
      {products.map((product) => (
        <li key={product.key} className="flex flex-wrap items-baseline gap-x-2">
          <span>{product.label}</span>
          {/* State is spelled out, not shown by colour alone. */}
          <span className={product.state === "active" ? "text-muted-foreground" : "text-amber-600"}>
            {product.state === "active" ? t("productOn") : t("productMissing")}
          </span>
        </li>
      ))}
    </ul>
  );
}

function Actions({
  status,
  loadFailed,
  busy,
  onConnect,
  onDisconnect,
}: {
  status: StatusResponse | null;
  loadFailed: boolean;
  busy: "connecting" | "disconnecting" | null;
  onConnect: () => void;
  onDisconnect: () => void;
}) {
  const t = useT("GoogleDriveConnection");
  if (!status || loadFailed) return null;
  const button = "h-8 px-3 font-normal";
  if (status.status === "active") {
    const missing = (status.products ?? []).some((product) => product.state === "missing_scopes");
    return (
      <div className="flex shrink-0 gap-2">
        {missing && (
          <Button
            onClick={onConnect}
            disabled={busy !== null}
            pending={busy === "connecting"}
            pendingLabel={t("opening")}
            className={button}
          >
            {t("reconnect")}
          </Button>
        )}
        <Button
          onClick={onDisconnect}
          disabled={busy !== null}
          pending={busy === "disconnecting"}
          pendingLabel={t("disconnecting")}
          className={button}
        >
          {t("disconnect")}
        </Button>
      </div>
    );
  }
  const label = status.status === "not_connected" ? t("connect") : t("reconnect");
  return (
    <Button
      onClick={onConnect}
      disabled={busy !== null}
      pending={busy === "connecting"}
      pendingLabel={t("opening")}
      className={button}
    >
      {label}
    </Button>
  );
}

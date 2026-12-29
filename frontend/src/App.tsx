import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";

import { AdminQaWorkspace } from "./features/admin/AdminQaWorkspace";
import { AnalyticsWorkspace } from "./features/analytics/AnalyticsWorkspace";
import { ChatWorkspace } from "./features/chat/ChatWorkspace";
import { SalesWorkspace } from "./features/leads/SalesWorkspace";
import { createAdminQaApiClient } from "./services/adminQaApi";
import { createAnalyticsApiClient } from "./services/analyticsApi";
import {
  createAuthApiClient,
  type AuthMeResponse,
  type AuthProvidersResponse,
  type WorkspaceSummary,
} from "./services/authApi";
import { createChatApiClient } from "./services/chatApi";
import { createPlatformApiClient } from "./services/platformApi";
import { createSalesApiClient, SalesApiError } from "./services/salesApi";
import type { PrincipalInfo } from "./types/sales";

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? "";
const DEV_TOKEN_ENABLED =
  (import.meta.env.VITE_ENABLE_DEV_TOKEN_LOGIN as string | undefined) !== "false";

type WorkspaceKey = "sales" | "analytics" | "chat" | "qa";

export function App() {
  // Bearer token fallback stays strictly in React memory (never localStorage or URL).
  // Google OAuth uses a server-side HttpOnly session cookie (maba_session).
  const tokenRef = useRef<string | null>(null);
  const cookieSessionRef = useRef<boolean>(false);

  const [tokenInput, setTokenInput] = useState("");
  const [showToken, setShowToken] = useState(false);
  const [principal, setPrincipal] = useState<PrincipalInfo | null>(null);
  const [displayName, setDisplayName] = useState<string | null>(null);
  const [authSource, setAuthSource] = useState<string>("unspecified");
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([]);
  const [providers, setProviders] = useState<AuthProvidersResponse | null>(null);
  const [checkingSession, setCheckingSession] = useState(true);
  const [activeWorkspace, setActiveWorkspace] = useState<WorkspaceKey>("chat");
  const [authLoading, setAuthLoading] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);

  const authClient = useMemo(() => createAuthApiClient(API_BASE_URL), []);

  const client = useMemo(
    () =>
      createSalesApiClient({
        baseUrl: API_BASE_URL,
        getAccessToken: () => tokenRef.current,
        isCookieSession: () => cookieSessionRef.current,
      }),
    []
  );

  const analyticsClient = useMemo(
    () =>
      createAnalyticsApiClient({
        baseUrl: API_BASE_URL,
        getAccessToken: () => tokenRef.current,
        isCookieSession: () => cookieSessionRef.current,
      }),
    []
  );

  const chatClient = useMemo(
    () =>
      createChatApiClient({
        baseUrl: API_BASE_URL,
        getAccessToken: () => tokenRef.current,
        isCookieSession: () => cookieSessionRef.current,
      }),
    []
  );

  const adminQaClient = useMemo(
    () =>
      createAdminQaApiClient({
        baseUrl: API_BASE_URL,
        getAccessToken: () => tokenRef.current,
        isCookieSession: () => cookieSessionRef.current,
      }),
    []
  );

  const platformClient = useMemo(
    () =>
      createPlatformApiClient({
        baseUrl: API_BASE_URL,
        getAccessToken: () => tokenRef.current,
        isCookieSession: () => cookieSessionRef.current,
      }),
    []
  );

  const applyMe = useCallback((me: AuthMeResponse | null) => {
    if (!me) return;
    setPrincipal({
      actor_id: me.actor_id,
      workspace_id: me.workspace_id,
      roles: me.roles,
      can_edit_leads: me.can_edit_leads,
      can_generate_drafts: me.can_generate_drafts,
      can_approve_and_send: me.can_approve_and_send,
    });
    setDisplayName(me.display_name || me.actor_id);
    setAuthSource(me.auth_source);
    setWorkspaces(me.workspaces);
    if (!me.roles.some((r) => r.toLowerCase() === "admin")) {
      setActiveWorkspace((prev) => (prev === "qa" ? "chat" : prev));
    }
  }, []);

  // On initial load, inspect OAuth providers and check existing HttpOnly cookie session.
  useEffect(() => {
    let active = true;
    const params = new URLSearchParams(window.location.search);
    const errCode = params.get("auth_error");
    if (errCode) {
      setAuthError(`Google sign-in could not be completed (${errCode}). Please try again.`);
      params.delete("auth_error");
      const cleanUrl = `${window.location.pathname}${params.toString() ? `?${params.toString()}` : ""}`;
      window.history.replaceState({}, "", cleanUrl);
    }

    Promise.allSettled([authClient.getProviders(), authClient.getMe()]).then(
      ([provRes, meRes]) => {
        if (!active) return;
        if (provRes.status === "fulfilled") setProviders(provRes.value);
        if (meRes.status === "fulfilled" && meRes.value) {
          cookieSessionRef.current = meRes.value.auth_source === "oauth_session";
          applyMe(meRes.value);
        }
        setCheckingSession(false);
      }
    );
    return () => {
      active = false;
    };
  }, [authClient, applyMe]);

  const isAdmin = useMemo(
    () => Boolean(principal?.roles.some((r) => r.toLowerCase() === "admin")),
    [principal]
  );

  const handleUnauthorized = useCallback(() => {
    tokenRef.current = null;
    cookieSessionRef.current = false;
    setPrincipal(null);
    setDisplayName(null);
    setWorkspaces([]);
    setActiveWorkspace("chat");
    setAuthError("Your session is missing, invalid, or expired. Sign in again.");
  }, []);

  async function handleConnect(event: FormEvent) {
    event.preventDefault();
    const cleaned = tokenInput.trim();
    if (!cleaned) {
      setAuthError("Please paste a valid bearer JWT issued by your identity provider.");
      return;
    }
    setAuthLoading(true);
    setAuthError(null);
    tokenRef.current = cleaned;
    cookieSessionRef.current = false;
    try {
      const verified = await client.getPrincipal();
      setPrincipal(verified);
      setDisplayName(verified.actor_id);
      setAuthSource("jwt");
      setWorkspaces([]);
      setTokenInput("");
      if (!verified.roles.some((r) => r.toLowerCase() === "admin")) {
        setActiveWorkspace((prev) => (prev === "qa" ? "chat" : prev));
      }
    } catch (err) {
      tokenRef.current = null;
      setPrincipal(null);
      if (err instanceof SalesApiError) {
        setAuthError(err.message);
      } else {
        setAuthError("Unable to reach authentication endpoint.");
      }
    } finally {
      setAuthLoading(false);
    }
  }

  async function handleSwitchWorkspace(workspaceId: string) {
    try {
      await authClient.switchWorkspace(workspaceId);
      const updated = await authClient.getMe();
      applyMe(updated);
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Failed to switch workspace.");
    }
  }

  async function handleSignOut() {
    if (cookieSessionRef.current) {
      try {
        await authClient.logout();
      } catch {
        // Proceed clearing client state regardless.
      }
    }
    tokenRef.current = null;
    cookieSessionRef.current = false;
    setPrincipal(null);
    setDisplayName(null);
    setWorkspaces([]);
    setActiveWorkspace("chat");
    setTokenInput("");
    setAuthError(null);
  }

  const subtitle =
    activeWorkspace === "sales"
      ? "Sales Agent — lead scoring, review, and approved follow-up emails"
      : activeWorkspace === "analytics"
        ? "Analytics Agent — dataset profiling, safe code execution, and charts"
        : activeWorkspace === "qa"
          ? "Admin Console — hand-off queue, knowledge base, diagnostics & security"
          : "Router & Chat — unified streaming entry point for Support RAG, Sales, and Analytics";

  const googleLoginHref = providers?.google.login_url
    ? `${API_BASE_URL.replace(/\/+$/, "")}${providers.google.login_url}`
    : null;

  return (
    <div className="app-shell">
      <header className="top-bar">
        <div className="brand">
          <h1>Multi-Agent Business Assistant</h1>
          <p>{subtitle}</p>
        </div>
        {principal && (
          <div className="principal-bar">
            <nav className="workspace-switcher" aria-label="Workspace modules">
              <button
                type="button"
                className={`switcher-btn ${activeWorkspace === "chat" ? "switcher-active" : ""}`}
                onClick={() => setActiveWorkspace("chat")}
                aria-pressed={activeWorkspace === "chat"}
              >
                Router &amp; Chat
              </button>
              <button
                type="button"
                className={`switcher-btn ${activeWorkspace === "sales" ? "switcher-active" : ""}`}
                onClick={() => setActiveWorkspace("sales")}
                aria-pressed={activeWorkspace === "sales"}
              >
                Sales Agent
              </button>
              <button
                type="button"
                className={`switcher-btn ${activeWorkspace === "analytics" ? "switcher-active" : ""}`}
                onClick={() => setActiveWorkspace("analytics")}
                aria-pressed={activeWorkspace === "analytics"}
              >
                Analytics Agent
              </button>
              {isAdmin && (
                <button
                  type="button"
                  className={`switcher-btn ${activeWorkspace === "qa" ? "switcher-active" : ""}`}
                  onClick={() => setActiveWorkspace("qa")}
                  aria-pressed={activeWorkspace === "qa"}
                >
                  Admin &amp; QA
                </button>
              )}
            </nav>
            <span className="muted">
              <strong style={{ color: "var(--ink-primary)" }}>{displayName ?? principal.actor_id}</strong>{" "}
              {workspaces.length > 1 ? (
                <select
                  aria-label="Active workspace"
                  value={principal.workspace_id}
                  onChange={(e) => void handleSwitchWorkspace(e.target.value)}
                  className="inline-ws-select"
                >
                  {workspaces.map((ws) => (
                    <option key={ws.id} value={ws.id}>
                      {ws.name} ({ws.id})
                    </option>
                  ))}
                </select>
              ) : (
                <>
                  · Workspace <span className="mono">{principal.workspace_id}</span>
                </>
              )}
            </span>
            <span className="badge" title={`Signed in via ${authSource}`}>
              {principal.roles.join(", ") || "no roles"}
            </span>
            <button type="button" className="btn-outline" onClick={() => void handleSignOut()}>
              Sign out
            </button>
          </div>
        )}
      </header>

      <main className="main-container">
        {checkingSession ? (
          <section className="card auth-card">
            <p className="muted" style={{ margin: 0 }}>Checking active session…</p>
          </section>
        ) : !principal ? (
          <section className="card auth-card stack" aria-labelledby="signin-heading">
            <div>
              <h2 id="signin-heading">Sign in to Multi-Agent Business Assistant</h2>
              <p className="muted" style={{ marginBlockEnd: 0 }}>
                Authenticate with Google OAuth 2.0 / OIDC (PKCE + HttpOnly server-side session)
                so workspace isolation and RBAC are enforced securely.
              </p>
            </div>
            {authError && (
              <div role="alert" className="banner banner-error">
                {authError}
              </div>
            )}

            {googleLoginHref ? (
              <a href={googleLoginHref} className="google-btn">
                Sign in with Google
              </a>
            ) : (
              <div className="banner banner-warn">
                Google OAuth is not configured yet.{" "}
                {providers?.google.setup_hint ??
                  "Add GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET to .env."}
              </div>
            )}

            {DEV_TOKEN_ENABLED && (
              <details className="provenance-details" open={!googleLoginHref}>
                <summary>Developer Bearer JWT Login (local testing / CI)</summary>
                <form onSubmit={handleConnect} style={{ marginBlockStart: "0.75rem" }}>
                  <div className="field">
                    <label htmlFor="bearer-token-input">
                      Access token (JWT) <span aria-hidden="true">*</span>
                    </label>
                    <div className="token-row">
                      <input
                        id="bearer-token-input"
                        name="access_token"
                        type={showToken ? "text" : "password"}
                        autoComplete="off"
                        autoCorrect="off"
                        autoCapitalize="none"
                        spellCheck={false}
                        required
                        value={tokenInput}
                        onChange={(event) => setTokenInput(event.target.value)}
                      />
                      <button
                        type="button"
                        className="btn-outline"
                        aria-pressed={showToken}
                        onClick={() => setShowToken((prev) => !prev)}
                      >
                        {showToken ? "Hide" : "Show"}
                      </button>
                    </div>
                  </div>
                  <button type="submit" className="btn-primary" disabled={authLoading}>
                    {authLoading ? "Verifying token..." : "Verify & enter workspace"}
                  </button>
                </form>
              </details>
            )}
          </section>
        ) : activeWorkspace === "qa" && isAdmin ? (
          <AdminQaWorkspace
            adminClient={adminQaClient}
            chatClient={chatClient}
            salesClient={client}
            analyticsClient={analyticsClient}
            platformClient={platformClient}
            onUnauthorized={handleUnauthorized}
          />
        ) : activeWorkspace === "analytics" ? (
          <AnalyticsWorkspace
            client={analyticsClient}
            onUnauthorized={handleUnauthorized}
          />
        ) : activeWorkspace === "sales" ? (
          <SalesWorkspace
            client={client}
            principal={principal}
            onUnauthorized={handleUnauthorized}
          />
        ) : (
          <ChatWorkspace
            chatClient={chatClient}
            analyticsClient={analyticsClient}
            platformClient={platformClient}
            onUnauthorized={handleUnauthorized}
          />
        )}
      </main>
    </div>
  );
}

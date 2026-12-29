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

function BrandMark() {
  return (
    <span className="brand-icon-box" aria-hidden="true">
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
        <path
          d="M12 3L20 7.5V16.5L12 21L4 16.5V7.5L12 3Z"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinejoin="round"
        />
        <circle cx="12" cy="12" r="3" fill="currentColor" />
      </svg>
    </span>
  );
}

function NavIcon({ name }: { name: WorkspaceKey }) {
  if (name === "chat") {
    return (
      <svg className="rail-nav-icon" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path
          d="M21 15a4 4 0 0 1-4 4H8l-5 3V7a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4v8Z"
          stroke="currentColor"
          strokeWidth="1.9"
          strokeLinejoin="round"
        />
      </svg>
    );
  }
  if (name === "sales") {
    return (
      <svg className="rail-nav-icon" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path
          d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"
          stroke="currentColor"
          strokeWidth="1.9"
          strokeLinecap="round"
        />
      </svg>
    );
  }
  if (name === "analytics") {
    return (
      <svg className="rail-nav-icon" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path
          d="M4 20h16M7 16v-5M12 16V8M17 16v-9"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
        />
      </svg>
    );
  }
  return (
    <svg className="rail-nav-icon" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path
        d="M12 2l8 4v6c0 5-3.4 9.7-8 11-4.6-1.3-8-6-8-11V6l8-4Zm-3 10 2 2 4-4"
        stroke="currentColor"
        strokeWidth="1.9"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

const VIEW_META: Record<WorkspaceKey, { title: string; subtitle: string }> = {
  chat: {
    title: "Router & Assistant Chat",
    subtitle: "Unified streaming dispatch to Support RAG, Sales, Analytics & Hand-off Queue",
  },
  sales: {
    title: "Sales Pipeline & Follow-Ups",
    subtitle: "Lead extraction, dual explainable scoring, human approval & Mailpit sandbox",
  },
  analytics: {
    title: "Analytics & Sandboxed Execution",
    subtitle: "CSV/XLSX profiling, validated pandas plans, interactive charts & safe exports",
  },
  qa: {
    title: "Admin Operations & QA Console",
    subtitle: "Hand-off queue, knowledge base manager, live diagnostics & security regressions",
  },
};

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

  const googleLoginHref = providers?.google.login_url
    ? `${API_BASE_URL.replace(/\/+$/, "")}${providers.google.login_url}`
    : null;

  if (checkingSession) {
    return (
      <div className="auth-split-shell">
        <div className="auth-brand-pane">
          <div className="auth-brand-mark">
            <BrandMark />
            <span>Multi-Agent Business Assistant</span>
          </div>
          <div className="auth-hero-copy">
            <h1>Restoring your workspace…</h1>
          </div>
          <div className="auth-footer-meta">WeIntern Team 2</div>
        </div>
        <div className="auth-form-pane">
          <section className="auth-card">
            <p className="muted" style={{ margin: 0 }}>Checking active session…</p>
          </section>
        </div>
      </div>
    );
  }

  if (!principal) {
    return (
      <div className="auth-split-shell">
        <aside className="auth-brand-pane">
          <div className="auth-brand-mark">
            <BrandMark />
            <span>Multi-Agent Business Assistant</span>
          </div>

          <div className="stack" style={{ gap: "1.75rem" }}>
            <div className="auth-hero-copy">
              <h1>One intelligent entry point for support, sales &amp; analytics.</h1>
              <p>
                A LangGraph-orchestrated business platform grounded in company PDFs,
                explainable lead scoring with human email approval, and sandboxed pandas
                execution.
              </p>
            </div>

            <div className="arch-preview" aria-label="System routing architecture overview">
              <div className="arch-preview-label">Live Orchestration Topology</div>
              <div className="arch-router-node">
                <span className="live-dot" />
                Main Router · prompt v1.1.0 (97% eval)
              </div>
              <div className="arch-spokes">
                <div className="arch-spoke">
                  <span className="spoke-dot dot-support" />
                  Support RAG (96 chunks)
                </div>
                <div className="arch-spoke">
                  <span className="spoke-dot dot-sales" />
                  Sales Pipeline &amp; Drafts
                </div>
                <div className="arch-spoke">
                  <span className="spoke-dot dot-analytics" />
                  Sandboxed Analytics
                </div>
                <div className="arch-spoke">
                  <span className="spoke-dot dot-handoff" />
                  Human Hand-off Queue
                </div>
              </div>
            </div>
          </div>

          <div className="auth-footer-meta">
            <span>WeIntern Team 2</span>
            <span>PostgreSQL · FastAPI · React</span>
            <span>PKCE OAuth 2.0 &amp; RBAC</span>
          </div>
        </aside>

        <main className="auth-form-pane">
          <section className="auth-card stack" aria-labelledby="signin-heading">
            <div>
              <h2 id="signin-heading">Sign in to your workspace</h2>
              <p className="muted" style={{ marginBlockEnd: 0 }}>
                Authenticate with Google OAuth 2.0 / OIDC (PKCE + HttpOnly session) so
                workspace isolation and role permissions are enforced server-side.
              </p>
            </div>

            {authError && (
              <div role="alert" className="banner banner-error">
                {authError}
              </div>
            )}

            {googleLoginHref ? (
              <a href={googleLoginHref} className="google-btn">
                <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
                  <path
                    fill="#4285F4"
                    d="M23.5 12.27c0-.85-.08-1.68-.22-2.48H12v4.69h6.45a5.5 5.5 0 0 1-2.39 3.61v3h3.87c2.26-2.08 3.57-5.15 3.57-8.82Z"
                  />
                  <path
                    fill="#34A853"
                    d="M12 24c3.24 0 5.95-1.07 7.93-2.91l-3.87-3c-1.07.72-2.44 1.15-4.06 1.15-3.12 0-5.77-2.11-6.72-4.95H1.28v3.11A12 12 0 0 0 12 24Z"
                  />
                  <path
                    fill="#FBBC05"
                    d="M5.28 14.29a7.17 7.17 0 0 1 0-4.58V6.6H1.28a12 12 0 0 0 0 10.8l4-3.11Z"
                  />
                  <path
                    fill="#EA4335"
                    d="M12 4.76c1.76 0 3.34.61 4.58 1.8l3.43-3.43C17.95 1.19 15.24 0 12 0A12 12 0 0 0 1.28 6.6l4 3.11c.95-2.84 3.6-4.95 6.72-4.95Z"
                  />
                </svg>
                Sign in with Google
              </a>
            ) : (
              <div className="banner banner-warn">
                Google OAuth is not configured yet.{" "}
                {providers?.google.setup_hint ??
                  "Set GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET in .env to enable Google sign-in."}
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
                  <button type="submit" className="btn-primary" disabled={authLoading} style={{ width: "100%" }}>
                    {authLoading ? "Verifying token..." : "Verify & enter workspace"}
                  </button>
                </form>
              </details>
            )}
          </section>
        </main>
      </div>
    );
  }

  const meta = VIEW_META[activeWorkspace];
  const navItems: Array<{ key: WorkspaceKey; label: string }> = [
    { key: "chat", label: "Router & Chat" },
    { key: "sales", label: "Sales Agent" },
    { key: "analytics", label: "Analytics Agent" },
    ...(isAdmin ? [{ key: "qa" as WorkspaceKey, label: "Admin & QA" }] : []),
  ];

  return (
    <div className="app-layout">
      <aside className="side-rail">
        <div className="rail-brand">
          <BrandMark />
          <div className="rail-brand-text">
            <strong>Multi-Agent AI</strong>
            <span>WeIntern Team 2</span>
          </div>
        </div>

        <div>
          <div className="rail-nav-label">Workspaces</div>
          <nav className="rail-nav" aria-label="Workspace modules">
            {navItems.map((item) => (
              <button
                key={item.key}
                type="button"
                className={`rail-nav-btn ${activeWorkspace === item.key ? "rail-nav-active" : ""}`}
                onClick={() => setActiveWorkspace(item.key)}
                aria-pressed={activeWorkspace === item.key}
              >
                <NavIcon name={item.key} />
                <span>{item.label}</span>
              </button>
            ))}
          </nav>
        </div>

        <div className="rail-footer">
          <div className="rail-user-card">
            <span className="rail-user-name">{displayName ?? principal.actor_id}</span>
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
              <span className="rail-user-meta" title={`Auth via ${authSource}`}>
                {principal.workspace_id}
              </span>
            )}
            <div className="rail-role-pills">
              {principal.roles.map((r) => (
                <span key={r} className="rail-role-pill">
                  {r}
                </span>
              ))}
            </div>
          </div>
          <button
            type="button"
            className="rail-signout-btn"
            onClick={() => void handleSignOut()}
          >
            Sign out
          </button>
        </div>
      </aside>

      <div className="content-column">
        <header className="top-bar">
          <div className="brand">
            <h1>{meta.title}</h1>
            <p>{meta.subtitle}</p>
          </div>
          <div className="principal-bar">
            <span className="live-pill">
              <span className="live-dot" />
              Session verified
            </span>
          </div>
        </header>

        <main className="main-container" key={activeWorkspace}>
          {activeWorkspace === "qa" && isAdmin ? (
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
    </div>
  );
}

import { useCallback, useMemo, useRef, useState, type FormEvent } from "react";

import { AdminQaWorkspace } from "./features/admin/AdminQaWorkspace";
import { AnalyticsWorkspace } from "./features/analytics/AnalyticsWorkspace";
import { ChatWorkspace } from "./features/chat/ChatWorkspace";
import { SalesWorkspace } from "./features/leads/SalesWorkspace";
import { createAdminQaApiClient } from "./services/adminQaApi";
import { createAnalyticsApiClient } from "./services/analyticsApi";
import { createChatApiClient } from "./services/chatApi";
import { createSalesApiClient, SalesApiError } from "./services/salesApi";
import type { PrincipalInfo } from "./types/sales";

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? "";

type WorkspaceKey = "sales" | "analytics" | "chat" | "qa";

export function App() {
  // Token stays strictly in React memory (never localStorage or URL).
  const tokenRef = useRef<string | null>(null);
  const [tokenInput, setTokenInput] = useState("");
  const [showToken, setShowToken] = useState(false);
  const [principal, setPrincipal] = useState<PrincipalInfo | null>(null);
  const [activeWorkspace, setActiveWorkspace] = useState<WorkspaceKey>("chat");
  const [authLoading, setAuthLoading] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);

  const client = useMemo(
    () =>
      createSalesApiClient({
        baseUrl: API_BASE_URL,
        getAccessToken: () => tokenRef.current,
      }),
    []
  );

  const analyticsClient = useMemo(
    () =>
      createAnalyticsApiClient({
        baseUrl: API_BASE_URL,
        getAccessToken: () => tokenRef.current,
      }),
    []
  );

  const chatClient = useMemo(
    () =>
      createChatApiClient({
        baseUrl: API_BASE_URL,
        getAccessToken: () => tokenRef.current,
      }),
    []
  );

  const adminQaClient = useMemo(
    () =>
      createAdminQaApiClient({
        baseUrl: API_BASE_URL,
        getAccessToken: () => tokenRef.current,
      }),
    []
  );

  const isAdmin = useMemo(
    () => Boolean(principal?.roles.some((r) => r.toLowerCase() === "admin")),
    [principal]
  );

  const handleUnauthorized = useCallback(() => {
    tokenRef.current = null;
    setPrincipal(null);
    setActiveWorkspace("chat");
    setAuthError("Your session token is missing, invalid, or expired. Sign in again.");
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
    try {
      const verified = await client.getPrincipal();
      setPrincipal(verified);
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

  function handleSignOut() {
    tokenRef.current = null;
    setPrincipal(null);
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
          ? "Testing & QA — live diagnostics, playgrounds, and security checks (Admin)"
          : "Router & Chat — unified entry point for Support RAG, Sales, and Analytics";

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
                  Testing &amp; QA
                </button>
              )}
            </nav>
            <span className="muted">
              <strong style={{ color: "var(--ink-primary)" }}>{principal.actor_id}</strong> ·
              Workspace <span className="mono">{principal.workspace_id}</span>
            </span>
            <span className="badge">{principal.roles.join(", ") || "no roles"}</span>
            <button type="button" className="btn-outline" onClick={handleSignOut}>
              Sign out
            </button>
          </div>
        )}
      </header>

      <main className="main-container">
        {!principal ? (
          <section className="card auth-card" aria-labelledby="signin-heading">
            <h2 id="signin-heading">Authenticate with Bearer Token</h2>
            <p className="muted">
              Paste a signed JWT issued by your identity provider. Identity, roles, and
              workspace access are verified server-side on every request. Tokens are kept
              in memory only and never saved to localStorage.
            </p>
            {authError && (
              <div role="alert" className="banner banner-error" style={{ marginBlockEnd: "0.85rem" }}>
                {authError}
              </div>
            )}
            <form onSubmit={handleConnect}>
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
          </section>
        ) : activeWorkspace === "qa" && isAdmin ? (
          <AdminQaWorkspace
            adminClient={adminQaClient}
            chatClient={chatClient}
            salesClient={client}
            analyticsClient={analyticsClient}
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
            onUnauthorized={handleUnauthorized}
          />
        )}
      </main>
    </div>
  );
}

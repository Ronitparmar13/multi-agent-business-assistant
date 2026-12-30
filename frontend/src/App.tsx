import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";

import { Antigravity } from "./components/Antigravity";
import { AdminQaWorkspace } from "./features/admin/AdminQaWorkspace";
import { AnalyticsWorkspace } from "./features/analytics/AnalyticsWorkspace";
import {
  formatShortTime,
  getThreadDotKind,
  makeConversationId,
  removeThread,
  summarizeThreadMeta,
  upsertThread,
  type ChatEntry,
  type ChatThread,
} from "./features/chat/chatHistory";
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
import { createSalesApiClient } from "./services/salesApi";
import type { PrincipalInfo } from "./types/sales";
import {
  createInitialVisitedWorkspaces,
  getSessionScopeKey,
  markWorkspaceVisited,
  resolveAllowedWorkspace,
  shouldRenderWorkspacePane,
  type WorkspaceKey,
} from "./workspaceKeepAlive";

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? "";

type AuthMode = "login" | "register";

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
  // Authentication uses server-side HttpOnly session cookies (maba_session).
  // No tokens are ever stored in browser JS, localStorage, or URLs.
  const cookieSessionRef = useRef<boolean>(false);

  const [authMode, setAuthMode] = useState<AuthMode>("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [showPassword, setShowPassword] = useState(false);

  const [principal, setPrincipal] = useState<PrincipalInfo | null>(null);
  const [displayName, setDisplayName] = useState<string | null>(null);
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([]);
  const [providers, setProviders] = useState<AuthProvidersResponse | null>(null);
  const [checkingSession, setCheckingSession] = useState(true);
  const [activeWorkspace, setActiveWorkspace] = useState<WorkspaceKey>("chat");
  const [visitedWorkspaces, setVisitedWorkspaces] = useState<ReadonlySet<WorkspaceKey>>(
    () => createInitialVisitedWorkspaces("chat")
  );
  const [threads, setThreads] = useState<ChatThread[]>([]);
  const [activeThreadId, setActiveThreadId] = useState<string>(() => makeConversationId());
  const [draftDatasetId, setDraftDatasetId] = useState("");
  const [authLoading, setAuthLoading] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);

  const authClient = useMemo(() => createAuthApiClient(API_BASE_URL), []);

  const client = useMemo(
    () =>
      createSalesApiClient({
        baseUrl: API_BASE_URL,
        getAccessToken: () => null,
        isCookieSession: () => cookieSessionRef.current,
      }),
    []
  );

  const analyticsClient = useMemo(
    () =>
      createAnalyticsApiClient({
        baseUrl: API_BASE_URL,
        getAccessToken: () => null,
        isCookieSession: () => cookieSessionRef.current,
      }),
    []
  );

  const chatClient = useMemo(
    () =>
      createChatApiClient({
        baseUrl: API_BASE_URL,
        getAccessToken: () => null,
        isCookieSession: () => cookieSessionRef.current,
      }),
    []
  );

  const adminQaClient = useMemo(
    () =>
      createAdminQaApiClient({
        baseUrl: API_BASE_URL,
        getAccessToken: () => null,
        isCookieSession: () => cookieSessionRef.current,
      }),
    []
  );

  const platformClient = useMemo(
    () =>
      createPlatformApiClient({
        baseUrl: API_BASE_URL,
        getAccessToken: () => null,
        isCookieSession: () => cookieSessionRef.current,
      }),
    []
  );

  const applyMe = useCallback((me: AuthMeResponse | null) => {
    if (!me) return;
    cookieSessionRef.current = true;
    setPrincipal({
      actor_id: me.actor_id,
      workspace_id: me.workspace_id,
      roles: me.roles,
      can_edit_leads: me.can_edit_leads,
      can_generate_drafts: me.can_generate_drafts,
      can_approve_and_send: me.can_approve_and_send,
    });
    setDisplayName(me.display_name || me.actor_id);
    setWorkspaces(me.workspaces);
    if (!me.roles.some((r) => r.toLowerCase() === "admin")) {
      setActiveWorkspace("chat");
    }
  }, []);

  useEffect(() => {
    let active = true;
    const params = new URLSearchParams(window.location.search);
    const errCode = params.get("auth_error");
    if (errCode) {
      setAuthError(`Sign-in could not be completed (${errCode}). Please try again.`);
      params.delete("auth_error");
      const cleanUrl = `${window.location.pathname}${params.toString() ? `?${params.toString()}` : ""}`;
      window.history.replaceState({}, "", cleanUrl);
    }

    Promise.allSettled([authClient.getProviders(), authClient.getMe()]).then(
      ([provRes, meRes]) => {
        if (!active) return;
        if (provRes.status === "fulfilled") setProviders(provRes.value);
        if (meRes.status === "fulfilled" && meRes.value) {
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

  const selectWorkspace = useCallback((next: WorkspaceKey) => {
    setActiveWorkspace(next);
    setVisitedWorkspaces((prev) => markWorkspaceVisited(prev, next));
  }, []);

  const resetSessionHistory = useCallback(() => {
    setThreads([]);
    setActiveThreadId(makeConversationId());
    setDraftDatasetId("");
  }, []);

  const hydrateThreads = useCallback(async () => {
    if (!cookieSessionRef.current) return;
    try {
      const saved = await chatClient.listThreads();
      if (!cookieSessionRef.current) return;
      setThreads(saved);
    } catch {
      // Non-fatal: keep UI responsive even if history fetch momentarily fails.
    }
  }, [chatClient]);

  useEffect(() => {
    if (principal) {
      void hydrateThreads();
    }
  }, [principal, hydrateThreads]);

  const handleThreadUpdate = useCallback(
    (threadId: string, entries: ChatEntry[], datasetId: string) => {
      if (entries.length === 0) return;
      const meta = summarizeThreadMeta(entries);
      const updatedThread: ChatThread = {
        id: threadId,
        title: meta.title,
        updatedAt: Date.now(),
        datasetId,
        entries,
        lastAgent: meta.lastAgent,
        isGreeting: meta.isGreeting,
        isGeneralChat: meta.isGeneralChat,
        handoffRequired: meta.handoffRequired,
      };
      setThreads((prev) => upsertThread(prev, updatedThread));
      if (threadId === activeThreadId) {
        setDraftDatasetId(datasetId);
      }
      if (cookieSessionRef.current) {
        void chatClient.saveThread(updatedThread);
      }
    },
    [activeThreadId, chatClient]
  );

  const handleDraftDatasetChange = useCallback(
    (threadId: string, datasetId: string) => {
      if (threadId === activeThreadId) {
        setDraftDatasetId(datasetId);
      }
      setThreads((prev) =>
        prev.map((t) => (t.id === threadId ? { ...t, datasetId } : t))
      );
    },
    [activeThreadId]
  );

  const handleStartNewChat = useCallback(() => {
    const freshId = makeConversationId();
    setActiveThreadId(freshId);
    setDraftDatasetId("");
    selectWorkspace("chat");
  }, [selectWorkspace]);

  const handleOpenThread = useCallback(
    (threadId: string) => {
      setActiveThreadId(threadId);
      setDraftDatasetId("");
      selectWorkspace("chat");
    },
    [selectWorkspace]
  );

  const handleDeleteThread = useCallback(
    (threadId: string) => {
      setThreads((prev) => removeThread(prev, threadId));
      if (cookieSessionRef.current) {
        void chatClient.deleteThread(threadId).catch(() => undefined);
      }
      setActiveThreadId((curr) => {
        if (curr === threadId) {
          setDraftDatasetId("");
          return makeConversationId();
        }
        return curr;
      });
    },
    [chatClient]
  );

  const activeThread = useMemo(
    () => threads.find((t) => t.id === activeThreadId) ?? null,
    [threads, activeThreadId]
  );

  const handleUnauthorized = useCallback(() => {
    cookieSessionRef.current = false;
    setPrincipal(null);
    setDisplayName(null);
    setWorkspaces([]);
    setActiveWorkspace("chat");
    setVisitedWorkspaces(createInitialVisitedWorkspaces("chat"));
    resetSessionHistory();
    setAuthError("Your session has expired. Please sign in again.");
  }, [resetSessionHistory]);

  async function handleEmailSubmit(event: FormEvent) {
    event.preventDefault();
    setAuthLoading(true);
    setAuthError(null);
    try {
      if (authMode === "register") {
        await authClient.register({
          email: email.trim(),
          password,
          display_name: fullName.trim(),
        });
      } else {
        await authClient.login({
          email: email.trim(),
          password,
        });
      }
      const me = await authClient.getMe();
      if (!me) {
        setAuthError("Session cookie could not be verified. Please try again.");
        return;
      }
      applyMe(me);
      setPassword("");
      setFullName("");
    } catch (err) {
      setAuthError(
        err instanceof Error ? err.message : "Authentication failed. Please try again."
      );
    } finally {
      setAuthLoading(false);
    }
  }

  async function handleSwitchWorkspace(workspaceId: string) {
    try {
      await authClient.switchWorkspace(workspaceId);
      const updated = await authClient.getMe();
      if (!updated) return;
      const nextIsAdmin = updated.roles.some((r) => r.toLowerCase() === "admin");
      const nextWorkspace = resolveAllowedWorkspace(activeWorkspace, nextIsAdmin);
      setActiveWorkspace(nextWorkspace);
      setVisitedWorkspaces(createInitialVisitedWorkspaces(nextWorkspace));
      resetSessionHistory();
      applyMe(updated);
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Failed to switch workspace.");
    }
  }

  async function handleSignOut() {
    try {
      await authClient.logout();
    } catch {
      // Clear local UI state regardless.
    }
    cookieSessionRef.current = false;
    setPrincipal(null);
    setDisplayName(null);
    setWorkspaces([]);
    setActiveWorkspace("chat");
    setVisitedWorkspaces(createInitialVisitedWorkspaces("chat"));
    resetSessionHistory();
    setPassword("");
    setAuthError(null);
  }

  const googleLoginHref = providers?.google.login_url
    ? `${API_BASE_URL.replace(/\/+$/, "")}${providers.google.login_url}`
    : null;

  if (checkingSession) {
    return (
      <div className="auth-split-shell">
        <div className="auth-brand-pane">
          <Antigravity
            className="antigravity-bg-layer"
            count={820}
            colors={["#14b8a6", "#0ea5e9", "#2563eb"]}
            opacity={0.72}
            waveSpeed={0.32}
            ambient={0.18}
          />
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
          <Antigravity
            className="antigravity-bg-layer"
            count={900}
            colors={["#14b8a6", "#0ea5e9", "#2563eb"]}
            opacity={0.78}
            waveSpeed={0.34}
            ambient={0.18}
            clickRipple
          />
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
            <span>HttpOnly Sessions &amp; RBAC</span>
          </div>
        </aside>

        <main className="auth-form-pane">
          <section className="auth-card stack" aria-labelledby="signin-heading">
            <div>
              <h2 id="signin-heading">
                {authMode === "login" ? "Sign in to your workspace" : "Create your account"}
              </h2>
              <p className="muted" style={{ marginBlockEnd: 0 }}>
                {authMode === "login"
                  ? "Enter your email and password to access your isolated workspace."
                  : "Register with your email to create an isolated personal workspace."}
              </p>
            </div>

            <div className="auth-mode-tabs" role="tablist" aria-label="Authentication mode">
              <button
                type="button"
                role="tab"
                aria-selected={authMode === "login"}
                className={`auth-mode-tab ${authMode === "login" ? "auth-mode-active" : ""}`}
                onClick={() => {
                  setAuthMode("login");
                  setAuthError(null);
                }}
              >
                Sign in
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={authMode === "register"}
                className={`auth-mode-tab ${authMode === "register" ? "auth-mode-active" : ""}`}
                onClick={() => {
                  setAuthMode("register");
                  setAuthError(null);
                }}
              >
                Create account
              </button>
            </div>

            {authError && (
              <div role="alert" className="banner banner-error">
                {authError}
              </div>
            )}

            <form onSubmit={handleEmailSubmit}>
              {authMode === "register" && (
                <div className="field">
                  <label htmlFor="auth-name-input">Full name</label>
                  <input
                    id="auth-name-input"
                    name="display_name"
                    type="text"
                    autoComplete="name"
                    placeholder="Priya Shah"
                    required
                    value={fullName}
                    onChange={(event) => setFullName(event.target.value)}
                  />
                </div>
              )}

              <div className="field">
                <label htmlFor="auth-email-input">Email address</label>
                <input
                  id="auth-email-input"
                  name="email"
                  type="email"
                  autoComplete="email"
                  placeholder="you@company.com"
                  required
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                />
              </div>

              <div className="field">
                <label htmlFor="auth-password-input">
                  Password {authMode === "register" ? "(min 8 characters)" : ""}
                </label>
                <div className="token-row">
                  <input
                    id="auth-password-input"
                    name="password"
                    type={showPassword ? "text" : "password"}
                    autoComplete={authMode === "login" ? "current-password" : "new-password"}
                    minLength={authMode === "register" ? 8 : 1}
                    required
                    value={password}
                    onChange={(event) => setPassword(event.target.value)}
                  />
                  <button
                    type="button"
                    className="btn-outline"
                    aria-pressed={showPassword}
                    onClick={() => setShowPassword((prev) => !prev)}
                  >
                    {showPassword ? "Hide" : "Show"}
                  </button>
                </div>
              </div>

              <button
                type="submit"
                className="btn-primary"
                disabled={authLoading}
                style={{ width: "100%", minHeight: "44px" }}
              >
                {authLoading
                  ? authMode === "login"
                    ? "Signing in..."
                    : "Creating account..."
                  : authMode === "login"
                    ? "Sign in"
                    : "Create account & enter workspace"}
              </button>
            </form>

            {googleLoginHref && (
              <>
                <div className="auth-divider">
                  <span>or</span>
                </div>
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
                  Continue with Google
                </a>
              </>
            )}
          </section>
        </main>
      </div>
    );
  }

  const meta = VIEW_META[activeWorkspace];
  const navItems: Array<{ key: WorkspaceKey; label: string }> = isAdmin
    ? [
        { key: "chat", label: "Router & Chat" },
        { key: "sales", label: "Sales Agent" },
        { key: "analytics", label: "Analytics Agent" },
        { key: "qa", label: "Admin & QA" },
      ]
    : [{ key: "chat", label: "Router & Chat" }];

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
                onClick={() => selectWorkspace(item.key)}
                aria-pressed={activeWorkspace === item.key}
              >
                <NavIcon name={item.key} />
                <span>{item.label}</span>
              </button>
            ))}
          </nav>
        </div>

        <div className="rail-history-section">
          <button
            type="button"
            className="rail-new-chat-btn"
            onClick={handleStartNewChat}
          >
            <span aria-hidden="true">+</span>
            <span>New chat</span>
          </button>

          <div className="rail-list-group" aria-label="Recent sessions">
            <div className="rail-nav-label">Recent</div>
            {threads.length === 0 ? (
              <p className="rail-empty-note">Your chat sessions will appear here.</p>
            ) : (
              <ul className="rail-history-list">
                {threads.map((thread) => {
                  const dotKind = getThreadDotKind(thread);
                  const isCurrent =
                    activeWorkspace === "chat" && thread.id === activeThreadId;
                  return (
                    <li
                      key={thread.id}
                      className={`rail-history-row ${isCurrent ? "rail-history-row-active" : ""}`}
                    >
                      <button
                        type="button"
                        className="rail-history-item"
                        onClick={() => handleOpenThread(thread.id)}
                        title={thread.title}
                      >
                        <span className={`spoke-dot rail-dot-${dotKind}`} aria-hidden="true" />
                        <span className="rail-history-copy">
                          <span className="rail-history-title">{thread.title}</span>
                          <span className="rail-history-meta">
                            {thread.entries.length} msg · {formatShortTime(thread.updatedAt)}
                          </span>
                        </span>
                      </button>
                      <button
                        type="button"
                        className="rail-history-delete"
                        aria-label={`Remove session ${thread.title}`}
                        title="Delete session"
                        onClick={() => handleDeleteThread(thread.id)}
                      >
                        ×
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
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
              <span className="rail-user-meta">{principal.workspace_id}</span>
            )}
            <div className="rail-role-pills">
              <span className="rail-role-pill">
                {isAdmin ? "ADMIN" : "USER"}
              </span>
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

        {/* Key by actor + workspace so tab switches keep state alive, while account or workspace changes reset cleanly. */}
        <main className="main-container" key={getSessionScopeKey(principal)}>
          {shouldRenderWorkspacePane("chat", activeWorkspace, visitedWorkspaces, isAdmin) && (
            <div className="tab-pane" hidden={activeWorkspace !== "chat"}>
              <ChatWorkspace
                chatClient={chatClient}
                analyticsClient={analyticsClient}
                platformClient={platformClient}
                isActive={activeWorkspace === "chat"}
                canAttachDatasets={isAdmin}
                canManageKb={isAdmin}
                conversationId={activeThreadId}
                entries={activeThread?.entries ?? []}
                selectedDatasetId={activeThread ? activeThread.datasetId : draftDatasetId}
                onThreadUpdate={handleThreadUpdate}
                onDatasetIdChange={handleDraftDatasetChange}
                onUnauthorized={handleUnauthorized}
              />
            </div>
          )}

          {shouldRenderWorkspacePane("sales", activeWorkspace, visitedWorkspaces, isAdmin) && (
            <div className="tab-pane" hidden={activeWorkspace !== "sales"}>
              <SalesWorkspace
                client={client}
                principal={principal}
                isActive={activeWorkspace === "sales"}
                onUnauthorized={handleUnauthorized}
              />
            </div>
          )}

          {shouldRenderWorkspacePane("analytics", activeWorkspace, visitedWorkspaces, isAdmin) && (
            <div className="tab-pane" hidden={activeWorkspace !== "analytics"}>
              <AnalyticsWorkspace
                client={analyticsClient}
                isActive={activeWorkspace === "analytics"}
                onUnauthorized={handleUnauthorized}
              />
            </div>
          )}

          {shouldRenderWorkspacePane("qa", activeWorkspace, visitedWorkspaces, isAdmin) && (
            <div className="tab-pane" hidden={activeWorkspace !== "qa"}>
              <AdminQaWorkspace
                adminClient={adminQaClient}
                chatClient={chatClient}
                salesClient={client}
                analyticsClient={analyticsClient}
                platformClient={platformClient}
                onUnauthorized={handleUnauthorized}
              />
            </div>
          )}
        </main>
      </div>
    </div>
  );
}

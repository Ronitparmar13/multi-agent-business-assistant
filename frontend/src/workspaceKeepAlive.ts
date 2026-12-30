export type WorkspaceKey = "sales" | "analytics" | "chat" | "qa";

export interface WorkspaceScope {
  actor_id: string;
  workspace_id: string;
}

export function getSessionScopeKey(scope: WorkspaceScope): string {
  return `${scope.actor_id}:${scope.workspace_id}`;
}

export function createInitialVisitedWorkspaces(
  initial: WorkspaceKey = "chat"
): ReadonlySet<WorkspaceKey> {
  return new Set<WorkspaceKey>([initial]);
}

export function markWorkspaceVisited(
  visited: ReadonlySet<WorkspaceKey>,
  next: WorkspaceKey
): ReadonlySet<WorkspaceKey> {
  if (visited.has(next)) return visited;
  const copy = new Set<WorkspaceKey>(visited);
  copy.add(next);
  return copy;
}

export function resolveAllowedWorkspace(
  desired: WorkspaceKey,
  isAdmin: boolean
): WorkspaceKey {
  if (!isAdmin) return "chat";
  return desired;
}

export function shouldRenderWorkspacePane(
  key: WorkspaceKey,
  activeWorkspace: WorkspaceKey,
  visitedWorkspaces: ReadonlySet<WorkspaceKey>,
  isAdmin: boolean
): boolean {
  if (!isAdmin && key !== "chat") return false;
  return activeWorkspace === key || visitedWorkspaces.has(key);
}

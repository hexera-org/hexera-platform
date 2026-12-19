export type OpsRun = {
  id: string;
  status: string;
  task_label: string | null;
  is_rerun?: boolean;
  created_at: string | null;
  review_outcome?: string | null;
};

export type RunTransition = {
  run: OpsRun;
  outcome: "succeeded" | "failed";
};

const ACTIVE_STATUSES = new Set(["running", "pending", "queued", "pending_review"]);

export function isRunActive(status: string): boolean {
  return ACTIVE_STATUSES.has(status);
}

export function formatRunTitle(run: Pick<OpsRun, "id" | "task_label" | "is_rerun">): string {
  const base = run.task_label?.trim() || `Run ${run.id.slice(0, 8)}`;
  return run.is_rerun ? `${base} (rerun)` : base;
}

export function detectCompletedTransitions(
  previous: readonly OpsRun[],
  next: readonly OpsRun[],
): RunTransition[] {
  if (previous.length === 0) {
    return [];
  }
  const prevById = new Map(previous.map((run) => [run.id, run]));
  const transitions: RunTransition[] = [];
  for (const run of next) {
    const prior = prevById.get(run.id);
    if (!prior || !isRunActive(prior.status)) {
      continue;
    }
    if (run.status === "succeeded" || run.status === "failed") {
      transitions.push({ run, outcome: run.status });
    }
  }
  return transitions;
}

/**
 * Minimal desktop polish CSS injected into console.hexera.ai so the app keeps
 * Hexera's real baked-in sidebar and workbench while removing website chrome
 * and integrating frameless macOS/Windows window controls cleanly.
 */
export function desktopCssForPlatform(platform: NodeJS.Platform): string {
  const shared = `
/* Hide website marketing navbar on auth routes */
header.nav {
  display: none !important;
}

/* Center auth card cleanly in the frameless desktop window */
main.auth {
  min-height: 100svh !important;
  padding-top: 2.5rem !important;
  padding-bottom: 2.5rem !important;
  display: flex !important;
  flex-direction: column !important;
  align-items: center !important;
  justify-content: center !important;
}

/* Top invisible drag strip for moving the frameless window without adding a bar */
body::before {
  content: "";
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  height: 36px;
  -webkit-app-region: drag;
  pointer-events: none;
  z-index: 1;
}

.sidebar__top,
#app > header,
.page__head {
  -webkit-app-region: drag;
}

.sidebar__top a,
.sidebar__top button,
#app > header button,
#app > header a,
#app > header .chip,
.page__head button,
.page__head a,
.shell__show {
  -webkit-app-region: no-drag;
}

/* Keep the collapsed Show Sidebar button clear of the upload filename bar */
.shell--hidden #upload-bar {
  padding-left: 3.25rem !important;
}
`;

  if (platform === "darwin") {
    return `${shared}
/* Tuck macOS hiddenInset traffic lights cleanly into Hexera's own sidebar */
.sidebar {
  padding-top: 2.75rem !important;
}

/* When Hexera's sidebar is collapsed, keep the Show Sidebar button clear of traffic lights */
.shell__show {
  left: 5.25rem !important;
  top: 0.5rem !important;
}

.shell--hidden #app > header,
.shell--hidden #upload-bar {
  padding-left: 7.75rem !important;
}

.shell--hidden .main > .page {
  padding-top: 3rem !important;
}
`;
  }

  if (platform === "win32") {
    return `${shared}
/* Keep Windows titleBarOverlay controls clear of header chips */
#app > header {
  padding-right: 9rem !important;
}
`;
  }

  return shared;
}

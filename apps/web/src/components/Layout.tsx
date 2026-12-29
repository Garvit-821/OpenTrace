import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useEffect, useId, useState } from "react";
import { Link, NavLink, useNavigate } from "react-router";
import { ApiClientError, logoutUser, type SessionOut } from "../api/client";
import { t } from "../i18n";
import { ErrorBanner } from "./ErrorBanner";
import { GitHubStarLink } from "./GitHubStarLink";
import {
  CloseIcon,
  CompareIcon,
  CpuIcon,
  DatasetIcon,
  MenuIcon,
  OpenTraceMark,
  PlayIcon,
  ProjectsIcon,
  SettingsIcon,
  WorkspaceIcon,
} from "./Icons";
import { ThemeToggle } from "./ThemeToggle";

interface LayoutProps {
  session: SessionOut;
  children: ReactNode;
}

function getInitials(displayName: string | null | undefined, email: string | undefined): string {
  const source = (displayName?.trim() || email?.split("@")[0] || "OT").trim();
  const parts = source.split(/[\s._-]+/).filter(Boolean);
  const first = parts[0]?.[0];
  const second = parts[1]?.[0];
  if (first && second) {
    return `${first}${second}`.toUpperCase();
  }
  return source.slice(0, 2).toUpperCase();
}

export function Layout({ session, children }: LayoutProps) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const sidebarId = useId();

  useEffect(() => {
    if (!sidebarOpen) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setSidebarOpen(false);
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [sidebarOpen]);

  function finishSignOut() {
    queryClient.removeQueries({
      predicate: (query) => query.queryKey[0] !== "setup" && query.queryKey[0] !== "auth",
    });
    queryClient.setQueryData(["auth", "me"], null);
    void queryClient.invalidateQueries({ queryKey: ["setup", "status"] });
    navigate("/login", { replace: true });
  }

  const logoutMutation = useMutation({
    mutationFn: logoutUser,
    onSuccess: finishSignOut,
    onError: (err) => {
      if (err instanceof ApiClientError && err.status === 401) {
        finishSignOut();
      }
    },
  });

  const logoutError =
    logoutMutation.error instanceof ApiClientError && logoutMutation.error.status === 401
      ? null
      : logoutMutation.error;

  const displayName = session.user?.display_name?.trim() || session.user?.email || t("app.name");
  const initials = getInitials(session.user?.display_name, session.user?.email);

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        {t("app.skipToContent")}
      </a>

      {sidebarOpen ? (
        <button
          type="button"
          className="sidebar-backdrop"
          aria-label={t("nav.closeMenu")}
          onClick={() => setSidebarOpen(false)}
        />
      ) : null}

      <aside id={sidebarId} className={`sidebar ${sidebarOpen ? "is-open" : ""}`}>
        <div className="sidebar-head">
          <Link className="brand-lockup" to="/projects">
            <span className="brand-logo">
              <OpenTraceMark size={24} />
            </span>
            <span className="brand-wordmark">{t("app.name")}</span>
          </Link>
          <button
            type="button"
            className="icon-btn sidebar-close"
            aria-label={t("nav.closeMenu")}
            onClick={() => setSidebarOpen(false)}
          >
            <CloseIcon size={16} />
          </button>
        </div>

        <nav className="sidebar-nav" aria-label={t("nav.primary")}>
          <NavLink
            className={({ isActive }) => `sidebar-link ${isActive ? "is-active" : ""}`}
            to="/projects"
            onClick={() => setSidebarOpen(false)}
          >
            <ProjectsIcon size={17} />
            <span>{t("nav.projects")}</span>
          </NavLink>
          <NavLink
            className={({ isActive }) => `sidebar-link ${isActive ? "is-active" : ""}`}
            to="/models"
            onClick={() => setSidebarOpen(false)}
          >
            <CpuIcon size={17} />
            <span>{t("nav.models")}</span>
          </NavLink>
          <NavLink
            className={({ isActive }) => `sidebar-link ${isActive ? "is-active" : ""}`}
            to="/datasets"
            onClick={() => setSidebarOpen(false)}
          >
            <DatasetIcon size={17} />
            <span>{t("nav.datasets")}</span>
          </NavLink>
          <NavLink
            className={({ isActive }) => `sidebar-link ${isActive ? "is-active" : ""}`}
            to="/runs"
            onClick={() => setSidebarOpen(false)}
          >
            <PlayIcon size={17} />
            <span>{t("nav.runs")}</span>
          </NavLink>
          <NavLink
            className={({ isActive }) => `sidebar-link ${isActive ? "is-active" : ""}`}
            to="/compare"
            onClick={() => setSidebarOpen(false)}
          >
            <CompareIcon size={17} />
            <span>{t("nav.compare")}</span>
          </NavLink>
          <NavLink
            className={({ isActive }) => `sidebar-link ${isActive ? "is-active" : ""}`}
            to="/workspace"
            onClick={() => setSidebarOpen(false)}
          >
            <WorkspaceIcon size={17} />
            <span>{t("nav.workspace")}</span>
          </NavLink>
          <NavLink
            className={({ isActive }) => `sidebar-link ${isActive ? "is-active" : ""}`}
            to="/settings"
            onClick={() => setSidebarOpen(false)}
          >
            <SettingsIcon size={17} />
            <span>{t("nav.settings")}</span>
          </NavLink>
        </nav>

        <div className="sidebar-foot">
          <ThemeToggle />
          <div className="user-badge">
            <span className="avatar" aria-hidden="true">
              {initials}
            </span>
            <div className="user-badge-meta">
              <span className="user-badge-name" dir="auto">
                {displayName}
              </span>
              {session.user?.email && session.user.display_name ? (
                <span className="user-badge-sub" dir="auto">
                  {session.user.email}
                </span>
              ) : (
                <span className="user-badge-sub">{session.role}</span>
              )}
            </div>
          </div>
        </div>
      </aside>

      <div className="workspace-pane">
        <header className="topbar">
          <div className="topbar-left">
            <button
              type="button"
              className="icon-btn menu-trigger"
              aria-label={t("nav.openMenu")}
              aria-expanded={sidebarOpen}
              aria-controls={sidebarId}
              onClick={() => setSidebarOpen((open) => !open)}
            >
              <MenuIcon size={18} />
            </button>
            <Link className="topbar-mobile-brand" to="/projects">
              <OpenTraceMark size={20} />
              <span>{t("app.name")}</span>
            </Link>
          </div>

          <div className="topbar-right">
            <GitHubStarLink variant="topbar" />
            <Link className="workspace-chip" to="/workspace">
              <WorkspaceIcon size={15} />
              <span dir="auto">{session.workspace.name}</span>
              <span className="workspace-chip-role">{session.role}</span>
            </Link>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              disabled={logoutMutation.isPending}
              onClick={() => logoutMutation.mutate()}
            >
              {logoutMutation.isPending ? t("nav.loggingOut") : t("nav.logout")}
            </button>
          </div>
        </header>

        <main id="main-content" className="workspace-main" tabIndex={-1}>
          <div className="workspace-inner">
            <ErrorBanner error={logoutError} />
            {children}
          </div>
        </main>
      </div>
    </div>
  );
}

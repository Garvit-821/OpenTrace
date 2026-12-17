import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { NavLink, useNavigate } from "react-router";
import { ApiClientError, logoutUser, type SessionOut } from "../api/client";
import { t } from "../i18n";
import { ErrorBanner } from "./ErrorBanner";

interface LayoutProps {
  session: SessionOut;
  children: ReactNode;
}

export function Layout({ session, children }: LayoutProps) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();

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

  return (
    <>
      <a className="skip-link" href="#main-content">
        {t("app.skipToContent")}
      </a>
      <header className="topbar">
        <div className="topbar-inner">
          <div className="nav-links">
            <NavLink className="brand" to="/projects">
              {t("app.name")}
            </NavLink>
            <span className="pill" dir="auto">
              {session.workspace.name}
            </span>
            <nav aria-label={t("nav.primary")}>
              <NavLink className="nav-link" to="/projects">
                {t("nav.projects")}
              </NavLink>
            </nav>
          </div>
          <div className="nav-links">
            {session.user ? (
              <span className="muted" dir="auto">
                {session.user.email}
              </span>
            ) : null}
            <button
              type="button"
              className="btn btn-secondary"
              disabled={logoutMutation.isPending}
              onClick={() => logoutMutation.mutate()}
            >
              {logoutMutation.isPending ? t("nav.loggingOut") : t("nav.logout")}
            </button>
          </div>
        </div>
      </header>
      <main id="main-content" className="container" tabIndex={-1}>
        <ErrorBanner error={logoutError} />
        {children}
      </main>
    </>
  );
}

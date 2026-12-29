import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router";
import { ApiClientError, getMe, getSetupStatus } from "./api/client";
import { ErrorBanner } from "./components/ErrorBanner";
import { OpenTraceMark } from "./components/Icons";
import { Layout } from "./components/Layout";
import { t } from "./i18n";
import { ComparePage } from "./pages/ComparePage";
import { DatasetsPage } from "./pages/DatasetsPage";
import { LoginPage, safeRedirectTarget } from "./pages/LoginPage";
import { ModelsPage } from "./pages/ModelsPage";
import { ProjectsPage } from "./pages/ProjectsPage";
import { RunsPage } from "./pages/RunsPage";
import { SettingsPage } from "./pages/SettingsPage";
import { SetupPage } from "./pages/SetupPage";
import { WorkspacePage } from "./pages/WorkspacePage";

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
        refetchOnWindowFocus: false,
      },
    },
  });
}

export function AppRoutes() {
  const location = useLocation();
  const setupQuery = useQuery({
    queryKey: ["setup", "status"],
    queryFn: getSetupStatus,
  });

  const meQuery = useQuery({
    queryKey: ["auth", "me"],
    enabled: setupQuery.data?.setup_required === false,
    queryFn: async () => {
      try {
        return await getMe();
      } catch (err) {
        if (err instanceof ApiClientError && err.status === 401) {
          return null;
        }
        throw err;
      }
    },
  });

  if (setupQuery.isPending || (setupQuery.data?.setup_required === false && meQuery.isPending)) {
    return (
      <main id="main-content" className="auth-shell" tabIndex={-1}>
        <div className="auth-card auth-card-compact" role="status">
          <div className="auth-loading-row">
            <span className="auth-mark-badge sm">
              <OpenTraceMark size={20} />
            </span>
            <span>{t("auth.loading")}</span>
          </div>
        </div>
      </main>
    );
  }

  const loadError = setupQuery.error ?? meQuery.error;
  if (loadError) {
    return (
      <main id="main-content" className="auth-shell" tabIndex={-1}>
        <div className="auth-card auth-card-body stack">
          <div className="auth-head">
            <span className="auth-mark-badge">
              <OpenTraceMark size={28} />
            </span>
            <div className="auth-title-block">
              <h1>{t("app.name")}</h1>
            </div>
          </div>
          <ErrorBanner error={loadError} fallbackKey="auth.sessionError" />
          <div>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => {
                if (setupQuery.isError) {
                  void setupQuery.refetch();
                } else if (meQuery.isError) {
                  void meQuery.refetch();
                }
              }}
            >
              {t("auth.retry")}
            </button>
          </div>
        </div>
      </main>
    );
  }

  const setupStatus = setupQuery.data;
  if (!setupStatus) return null;

  if (setupStatus.setup_required) {
    return (
      <Routes>
        <Route path="/setup" element={<SetupPage status={setupStatus} />} />
        <Route path="*" element={<Navigate to="/setup" replace />} />
      </Routes>
    );
  }

  const session = meQuery.data;
  if (!session) {
    const redirectFrom = `${location.pathname}${location.search}${location.hash}`;
    return (
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="*" element={<Navigate to="/login" replace state={{ from: redirectFrom }} />} />
      </Routes>
    );
  }

  return (
    <Layout session={session}>
      <Routes>
        <Route path="/login" element={<PostAuthRedirect />} />
        <Route path="/setup" element={<Navigate to="/projects" replace />} />
        <Route path="/projects" element={<ProjectsPage session={session} />} />
        <Route path="/models" element={<ModelsPage />} />
        <Route path="/datasets" element={<DatasetsPage />} />
        <Route path="/runs" element={<RunsPage />} />
        <Route path="/compare" element={<ComparePage />} />
        <Route path="/workspace" element={<WorkspacePage session={session} />} />
        <Route path="/settings" element={<SettingsPage session={session} />} />
        <Route path="*" element={<Navigate to="/projects" replace />} />
      </Routes>
    </Layout>
  );
}

function PostAuthRedirect() {
  const location = useLocation();
  return <Navigate to={safeRedirectTarget(location.state)} replace />;
}

export function App() {
  const [queryClient] = useState(createQueryClient);
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AppRoutes />
      </BrowserRouter>
    </QueryClientProvider>
  );
}

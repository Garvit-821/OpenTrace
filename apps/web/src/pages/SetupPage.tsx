import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useEffect, useId, useState } from "react";
import { useNavigate } from "react-router";
import { ApiClientError, type SetupStatus, setupOwner } from "../api/client";
import { ErrorBanner } from "../components/ErrorBanner";
import { t } from "../i18n";

interface SetupPageProps {
  status: SetupStatus;
}

export function SetupPage({ status }: SetupPageProps) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [bootstrapToken, setBootstrapToken] = useState("");
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [workspaceName, setWorkspaceName] = useState(() => t("setup.workspaceDefault"));
  const [validationError, setValidationError] = useState<Error | null>(null);

  const idToken = useId();
  const idEmail = useId();
  const idName = useId();
  const idPassword = useId();
  const idPasswordHint = useId();
  const idWorkspace = useId();

  useEffect(() => {
    document.title = t("page.title", { title: t("setup.title") });
  }, []);

  const mutation = useMutation({
    mutationFn: setupOwner,
    onSuccess: (session) => {
      queryClient.removeQueries({
        predicate: (query) => query.queryKey[0] !== "setup" && query.queryKey[0] !== "auth",
      });
      queryClient.setQueryData(["setup", "status"], {
        setup_required: false,
        setup_enabled: status.setup_enabled,
      });
      queryClient.setQueryData(["auth", "me"], session);
      navigate("/projects", { replace: true });
    },
  });

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmedWorkspace = workspaceName.trim();
    if (!trimmedWorkspace) {
      setValidationError(new Error(t("setup.workspaceRequired")));
      return;
    }
    setValidationError(null);
    mutation.mutate({
      bootstrap_token: bootstrapToken,
      email: email.trim(),
      password,
      display_name: displayName.trim() ? displayName.trim() : null,
      workspace_name: trimmedWorkspace,
    });
  }

  const alreadyCompleted = mutation.error instanceof ApiClientError && mutation.error.status === 409;

  return (
    <main id="main-content" className="auth-shell" tabIndex={-1}>
      <section className="card stack">
        <div>
          <h1>{t("setup.title")}</h1>
          <p className="muted">{t("setup.subtitle")}</p>
        </div>

        {!status.setup_enabled ? (
          <div className="alert alert-warn" role="status">
            {t("setup.disabledBanner")}
          </div>
        ) : null}

        <ErrorBanner error={validationError ?? mutation.error} />
        {alreadyCompleted ? (
          <div>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => {
                queryClient.setQueryData(["setup", "status"], {
                  setup_required: false,
                  setup_enabled: status.setup_enabled,
                });
                void queryClient.invalidateQueries({ queryKey: ["setup", "status"] });
                navigate("/login", { replace: true });
              }}
            >
              {t("setup.goToLogin")}
            </button>
          </div>
        ) : null}

        <form className="stack" onSubmit={onSubmit}>
          <div className="field">
            <label htmlFor={idToken}>{t("setup.bootstrapToken")}</label>
            <input
              id={idToken}
              type="password"
              required
              disabled={!status.setup_enabled || mutation.isPending}
              value={bootstrapToken}
              onChange={(e) => setBootstrapToken(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor={idEmail}>{t("setup.email")}</label>
            <input
              id={idEmail}
              type="email"
              required
              autoComplete="email"
              disabled={!status.setup_enabled || mutation.isPending}
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor={idName}>{t("setup.displayName")}</label>
            <input
              id={idName}
              type="text"
              autoComplete="name"
              disabled={!status.setup_enabled || mutation.isPending}
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor={idPassword}>{t("setup.password")}</label>
            <input
              id={idPassword}
              type="password"
              required
              minLength={12}
              aria-describedby={idPasswordHint}
              autoComplete="new-password"
              disabled={!status.setup_enabled || mutation.isPending}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
            <span id={idPasswordHint} className="muted">
              {t("setup.passwordHint")}
            </span>
          </div>
          <div className="field">
            <label htmlFor={idWorkspace}>{t("setup.workspaceName")}</label>
            <input
              id={idWorkspace}
              type="text"
              required
              disabled={!status.setup_enabled || mutation.isPending}
              value={workspaceName}
              onChange={(e) => {
                setValidationError(null);
                setWorkspaceName(e.target.value);
              }}
            />
          </div>
          <button
            type="submit"
            className="btn btn-primary"
            disabled={!status.setup_enabled || mutation.isPending}
          >
            {mutation.isPending ? t("setup.submitting") : t("setup.submit")}
          </button>
        </form>
      </section>
    </main>
  );
}

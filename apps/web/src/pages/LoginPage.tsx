import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useEffect, useId, useState } from "react";
import { useLocation, useNavigate } from "react-router";
import { loginUser } from "../api/client";
import { ErrorBanner } from "../components/ErrorBanner";
import { IconInput, SecretInput } from "../components/FormFields";
import { GitHubStarLink } from "../components/GitHubStarLink";
import { LockIcon, MailIcon, OpenTraceMark } from "../components/Icons";
import { t } from "../i18n";

export function safeRedirectTarget(state: unknown): string {
  if (!state || typeof state !== "object" || !("from" in state)) {
    return "/projects";
  }
  const raw = (state as { from: unknown }).from;
  if (typeof raw !== "string") {
    return "/projects";
  }
  if (!raw.startsWith("/") || raw.startsWith("//") || raw.includes("\\")) {
    return "/projects";
  }
  const pathname = raw.split(/[?#]/, 1)[0];
  if (pathname === "/login" || pathname === "/setup") {
    return "/projects";
  }
  return raw;
}

export function LoginPage() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const idEmail = useId();
  const idPassword = useId();

  useEffect(() => {
    document.title = t("page.title", { title: t("login.title") });
  }, []);

  const target = safeRedirectTarget(location.state);

  const mutation = useMutation({
    mutationFn: loginUser,
    onSuccess: (session) => {
      queryClient.removeQueries({
        predicate: (query) => query.queryKey[0] !== "setup" && query.queryKey[0] !== "auth",
      });
      queryClient.setQueryData(["auth", "me"], session);
      navigate(target, { replace: true });
    },
  });

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    mutation.mutate({ email: email.trim(), password });
  }

  return (
    <main id="main-content" className="auth-shell" tabIndex={-1}>
      <section className="auth-card">
        <div className="auth-accent" aria-hidden="true" />
        <div className="auth-card-body stack">
          <div className="auth-head">
            <div className="auth-mark-badge">
              <OpenTraceMark size={28} />
            </div>
            <div className="auth-title-block">
              <h1>{t("login.title")}</h1>
              <p className="muted">{t("login.subtitle")}</p>
            </div>
          </div>

          <ErrorBanner error={mutation.error} />

          <form className="auth-form" onSubmit={onSubmit}>
            <div className="field">
              <label htmlFor={idEmail}>{t("login.email")}</label>
              <IconInput
                id={idEmail}
                icon={<MailIcon size={16} />}
                type="email"
                placeholder={t("login.emailPlaceholder")}
                required
                autoComplete="email"
                disabled={mutation.isPending}
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </div>

            <div className="field">
              <label htmlFor={idPassword}>{t("login.password")}</label>
              <SecretInput
                id={idPassword}
                icon={<LockIcon size={16} />}
                showLabel={t("setup.showPassword")}
                hideLabel={t("setup.hidePassword")}
                required
                autoComplete="current-password"
                disabled={mutation.isPending}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </div>

            <button type="submit" className="btn btn-primary btn-full" disabled={mutation.isPending}>
              {mutation.isPending ? t("login.submitting") : t("login.submit")}
            </button>
          </form>

          <div className="auth-footer">
            <p className="auth-footnote">{t("auth.securityNote")}</p>
            <GitHubStarLink variant="auth" />
          </div>
        </div>
      </section>
    </main>
  );
}

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useEffect, useId, useState } from "react";
import { useLocation, useNavigate } from "react-router";
import { loginUser } from "../api/client";
import { ErrorBanner } from "../components/ErrorBanner";
import { t } from "../i18n";

function safeRedirectTarget(state: unknown): string {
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
      <section className="card stack">
        <div>
          <h1>{t("login.title")}</h1>
          <p className="muted">{t("login.subtitle")}</p>
        </div>

        <ErrorBanner error={mutation.error} />

        <form className="stack" onSubmit={onSubmit}>
          <div className="field">
            <label htmlFor={idEmail}>{t("login.email")}</label>
            <input
              id={idEmail}
              type="email"
              required
              autoComplete="email"
              disabled={mutation.isPending}
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor={idPassword}>{t("login.password")}</label>
            <input
              id={idPassword}
              type="password"
              required
              autoComplete="current-password"
              disabled={mutation.isPending}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>
          <button type="submit" className="btn btn-primary" disabled={mutation.isPending}>
            {mutation.isPending ? t("login.submitting") : t("login.submit")}
          </button>
        </form>
      </section>
    </main>
  );
}

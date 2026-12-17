import { ApiClientError } from "../api/client";
import { type MessageKey, t } from "../i18n";

interface ErrorBannerProps {
  error: unknown;
  fallbackKey?: MessageKey;
}

export function ErrorBanner({ error, fallbackKey = "error.generic" }: ErrorBannerProps) {
  if (!error) return null;
  const message = error instanceof Error && error.message ? error.message : t(fallbackKey);
  const requestId = error instanceof ApiClientError ? error.requestId : null;
  const problems = error instanceof ApiClientError ? error.problems : [];
  const counts = new Map<string, number>();
  const problemItems = problems.map((problem) => {
    const path = problem.loc.filter((part, i) => !(i === 0 && part === "body")).join(".");
    const text = path ? `${path}: ${problem.msg}` : problem.msg;
    const seen = (counts.get(text) ?? 0) + 1;
    counts.set(text, seen);
    return { key: seen === 1 ? text : `${text}#${seen}`, text };
  });
  return (
    <div className="alert alert-error" role="alert">
      <div>{message}</div>
      {problemItems.length > 0 ? (
        <ul className="error-list">
          {problemItems.map((item) => (
            <li key={item.key}>{item.text}</li>
          ))}
        </ul>
      ) : null}
      {requestId ? <div className="mono">{t("error.requestId", { id: requestId })}</div> : null}
    </div>
  );
}

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useEffect, useId, useState } from "react";
import {
  type ApiKeyOut,
  createApiKey,
  getHealthReady,
  listApiKeys,
  revokeApiKey,
  rotateApiKey,
  type SessionOut,
} from "../api/client";
import { ErrorBanner } from "../components/ErrorBanner";
import { PlusIcon, ServerStackIcon } from "../components/Icons";
import { Modal } from "../components/Modal";
import { formatDateTime, t } from "../i18n";

interface SettingsPageProps {
  session: SessionOut;
}

const SCOPES = ["read", "write", "ingest", "admin"] as const;
type ScopeValue = (typeof SCOPES)[number];

export function SettingsPage({ session }: SettingsPageProps) {
  const queryClient = useQueryClient();
  const [createOpen, setCreateOpen] = useState(false);
  const [keyName, setKeyName] = useState("");
  const [selectedScopes, setSelectedScopes] = useState<ScopeValue[]>(["read", "write"]);
  const [revealedKey, setRevealedKey] = useState<string | null>(null);
  const idKeyName = useId();

  useEffect(() => {
    document.title = t("page.title", { title: t("settings.title") });
  }, []);

  const isAdminUser = session.api_key_id === null && (session.role === "owner" || session.role === "admin");

  const healthQuery = useQuery({
    queryKey: ["health", "ready"],
    queryFn: getHealthReady,
  });

  const keysQuery = useQuery({
    queryKey: ["api-keys"],
    queryFn: listApiKeys,
    enabled: isAdminUser,
  });

  const createMutation = useMutation({
    mutationFn: createApiKey,
    onSuccess: async (created) => {
      setRevealedKey(created.key);
      setKeyName("");
      setCreateOpen(false);
      await queryClient.invalidateQueries({ queryKey: ["api-keys"] });
    },
  });

  const revokeMutation = useMutation({
    mutationFn: revokeApiKey,
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["api-keys"] });
    },
  });

  const rotateMutation = useMutation({
    mutationFn: rotateApiKey,
    onSuccess: async (created) => {
      setRevealedKey(created.key);
      await queryClient.invalidateQueries({ queryKey: ["api-keys"] });
    },
  });

  function toggleScope(scope: ScopeValue) {
    setSelectedScopes((prev) =>
      prev.includes(scope)
        ? prev.length > 1
          ? prev.filter((item) => item !== scope)
          : prev
        : [...prev, scope],
    );
  }

  function onCreateSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = keyName.trim();
    if (!trimmed) return;
    createMutation.mutate({ name: trimmed, scopes: selectedScopes });
  }

  return (
    <div className="stack-lg">
      <div className="page-header">
        <div className="page-header-copy">
          <h1>{t("settings.title")}</h1>
          <p className="page-subtitle">{t("settings.subtitle")}</p>
        </div>
        {isAdminUser ? (
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => {
              createMutation.reset();
              setCreateOpen(true);
            }}
          >
            <PlusIcon size={16} />
            <span>{t("settings.createKey")}</span>
          </button>
        ) : null}
      </div>

      <section className="surface-card stack" aria-label={t("settings.healthTitle")}>
        <div className="section-head">
          <div className="section-icon">
            <ServerStackIcon size={17} />
          </div>
          <div>
            <h2>{t("settings.healthTitle")}</h2>
            {healthQuery.isPending ? (
              <p className="muted" role="status">
                {t("settings.healthLoading")}
              </p>
            ) : healthQuery.isError ? (
              <p className="muted">{t("settings.healthError")}</p>
            ) : (
              <div className="meta-pill-row">
                <span className="meta-pill">
                  <span
                    className={`status-dot ${healthQuery.data?.status === "ok" ? "is-live" : "is-off"}`}
                    aria-hidden="true"
                  />
                  <span>
                    {healthQuery.data?.status === "ok"
                      ? t("settings.healthOk")
                      : t("settings.healthDegraded")}
                  </span>
                </span>
                {healthQuery.data?.checks
                  ? Object.entries(healthQuery.data.checks).map(([name, state]) => (
                      <span key={name} className="meta-pill mono">
                        {name}: {state}
                      </span>
                    ))
                  : null}
              </div>
            )}
          </div>
        </div>
      </section>

      <section className="surface-card stack" aria-label={t("settings.keysTitle")}>
        <div>
          <h2>{t("settings.keysTitle")}</h2>
          <p className="muted">{t("settings.keysSubtitle")}</p>
        </div>

        {revealedKey ? (
          <div className="alert alert-info stack" role="status">
            <strong>{t("settings.keyCreatedBanner")}</strong>
            <code className="mono">{revealedKey}</code>
          </div>
        ) : null}

        {!isAdminUser ? (
          <p className="muted">{t("settings.keysAdminOnly")}</p>
        ) : keysQuery.isPending ? (
          <p className="muted" role="status">
            {t("settings.keysLoading")}
          </p>
        ) : keysQuery.isError ? (
          <div className="stack">
            <ErrorBanner error={keysQuery.error} fallbackKey="settings.keysLoadError" />
            <div>
              <button type="button" className="btn btn-secondary" onClick={() => keysQuery.refetch()}>
                {t("auth.retry")}
              </button>
            </div>
          </div>
        ) : (keysQuery.data ?? []).length === 0 ? (
          <p className="muted">{t("settings.keysEmpty")}</p>
        ) : (
          <div className="stack">
            <ErrorBanner error={revokeMutation.error ?? rotateMutation.error} />
            <ul className="entity-list">
              {(keysQuery.data ?? []).map((item: ApiKeyOut) => {
                const revoked = item.revoked_at !== null;
                return (
                  <li key={item.id} className="entity-row">
                    <div className="entity-info">
                      <div className="entity-title-row">
                        <strong dir="auto">{item.name}</strong>
                        <span className="meta-pill mono">{item.key_prefix}…</span>
                        <span className={`meta-pill ${revoked ? "is-muted" : ""}`}>
                          <span
                            className={`status-dot ${revoked ? "is-off" : "is-live"}`}
                            aria-hidden="true"
                          />
                          <span>{revoked ? t("settings.keyRevoked") : t("settings.keyActive")}</span>
                        </span>
                      </div>
                      <div className="meta-pill-row">
                        {item.scopes.map((scope) => (
                          <span key={scope} className="meta-pill mono">
                            {scope}
                          </span>
                        ))}
                        <span className="meta-pill">
                          {item.last_used_at
                            ? t("settings.keyLastUsed", { date: formatDateTime(item.last_used_at) })
                            : t("settings.keyNeverUsed")}
                        </span>
                      </div>
                    </div>
                    {!revoked ? (
                      <div className="entity-controls">
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          disabled={rotateMutation.isPending || revokeMutation.isPending}
                          onClick={() => rotateMutation.mutate(item.id)}
                        >
                          {t("settings.keyRotate")}
                        </button>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          disabled={rotateMutation.isPending || revokeMutation.isPending}
                          onClick={() => revokeMutation.mutate(item.id)}
                        >
                          {t("settings.keyRevoke")}
                        </button>
                      </div>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          </div>
        )}
      </section>

      <Modal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title={t("settings.createKeyHeading")}
        closeLabel={t("modal.close")}
      >
        <div className="stack">
          <ErrorBanner error={createMutation.error} />
          <form className="stack" onSubmit={onCreateSubmit}>
            <div className="field">
              <label htmlFor={idKeyName}>{t("settings.keyName")}</label>
              <input
                id={idKeyName}
                className="input-control"
                type="text"
                placeholder={t("settings.keyNamePlaceholder")}
                required
                disabled={createMutation.isPending}
                value={keyName}
                onChange={(e) => setKeyName(e.target.value)}
              />
            </div>
            <div className="field">
              <span>{t("settings.keyScopes")}</span>
              <div className="scope-grid">
                {SCOPES.map((scope) => (
                  <label key={scope} className="scope-chip">
                    <input
                      type="checkbox"
                      checked={selectedScopes.includes(scope)}
                      disabled={createMutation.isPending}
                      onChange={() => toggleScope(scope)}
                    />
                    <span className="mono">{scope}</span>
                  </label>
                ))}
              </div>
            </div>
            <div className="modal-actions">
              <button
                type="button"
                className="btn btn-secondary"
                disabled={createMutation.isPending}
                onClick={() => setCreateOpen(false)}
              >
                {t("projects.cancel")}
              </button>
              <button type="submit" className="btn btn-primary" disabled={createMutation.isPending}>
                {createMutation.isPending ? t("settings.keyCreating") : t("settings.keyCreateSubmit")}
              </button>
            </div>
          </form>
        </div>
      </Modal>
    </div>
  );
}

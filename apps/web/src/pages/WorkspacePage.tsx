import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useEffect, useId, useState } from "react";
import { createMember, listMembers, type MemberOut, type SessionOut, updateMember } from "../api/client";
import { ErrorBanner } from "../components/ErrorBanner";
import { SecretInput } from "../components/FormFields";
import { LockIcon, PlusIcon, WorkspaceIcon } from "../components/Icons";
import { Modal } from "../components/Modal";
import { t } from "../i18n";

interface WorkspacePageProps {
  session: SessionOut;
}

const ROLES = ["owner", "admin", "member", "viewer"] as const;
type RoleValue = (typeof ROLES)[number];

export function WorkspacePage({ session }: WorkspacePageProps) {
  const queryClient = useQueryClient();
  const [addOpen, setAddOpen] = useState(false);
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<RoleValue>("member");

  const idEmail = useId();
  const idName = useId();
  const idPass = useId();
  const idRole = useId();

  useEffect(() => {
    document.title = t("page.title", { title: t("workspace.title") });
  }, []);

  const isAdminUser = session.api_key_id === null && (session.role === "owner" || session.role === "admin");

  const membersQuery = useQuery({
    queryKey: ["members"],
    queryFn: listMembers,
    enabled: isAdminUser,
  });

  const createMutation = useMutation({
    mutationFn: createMember,
    onSuccess: async () => {
      setEmail("");
      setDisplayName("");
      setPassword("");
      setRole("member");
      setAddOpen(false);
      await queryClient.invalidateQueries({ queryKey: ["members"] });
    },
  });

  const updateMutation = useMutation({
    mutationFn: ({ userId, body }: { userId: string; body: { role?: RoleValue; is_active?: boolean } }) =>
      updateMember(userId, body),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["members"] });
    },
  });

  function onAddSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    createMutation.mutate({
      email: email.trim(),
      display_name: displayName.trim() ? displayName.trim() : null,
      password,
      role,
    });
  }

  return (
    <div className="stack-lg">
      <div className="page-header">
        <div className="page-header-copy">
          <h1>{t("workspace.title")}</h1>
          <p className="page-subtitle">{t("workspace.subtitle")}</p>
        </div>
        {isAdminUser ? (
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => {
              createMutation.reset();
              setAddOpen(true);
            }}
          >
            <PlusIcon size={16} />
            <span>{t("workspace.addMember")}</span>
          </button>
        ) : null}
      </div>

      <section className="surface-card stack" aria-label={t("workspace.overviewTitle")}>
        <div className="section-head">
          <div className="section-icon">
            <WorkspaceIcon size={17} />
          </div>
          <div>
            <h2>{session.workspace.name}</h2>
            <p className="muted mono">{session.workspace.slug}</p>
          </div>
        </div>
        <div className="detail-grid">
          <div className="detail-cell">
            <span className="detail-label">{t("workspace.slugLabel")}</span>
            <span className="detail-value mono">{session.workspace.slug}</span>
          </div>
          <div className="detail-cell">
            <span className="detail-label">{t("workspace.roleLabel")}</span>
            <span className="detail-value">{session.role}</span>
          </div>
          <div className="detail-cell">
            <span className="detail-label">{t("workspace.scopesLabel")}</span>
            <div className="meta-pill-row">
              {session.scopes.map((scope) => (
                <span key={scope} className="meta-pill mono">
                  {scope}
                </span>
              ))}
            </div>
          </div>
        </div>
      </section>

      <section className="surface-card stack" aria-label={t("workspace.membersTitle")}>
        <div>
          <h2>{t("workspace.membersTitle")}</h2>
          <p className="muted">{t("workspace.membersSubtitle", { name: session.workspace.name })}</p>
        </div>

        {!isAdminUser ? (
          <p className="muted">{t("workspace.membersAdminOnly")}</p>
        ) : membersQuery.isPending ? (
          <p className="muted" role="status">
            {t("workspace.membersLoading")}
          </p>
        ) : membersQuery.isError ? (
          <div className="stack">
            <ErrorBanner error={membersQuery.error} fallbackKey="workspace.membersLoadError" />
            <div>
              <button type="button" className="btn btn-secondary" onClick={() => membersQuery.refetch()}>
                {t("auth.retry")}
              </button>
            </div>
          </div>
        ) : (
          <div className="stack">
            <ErrorBanner error={updateMutation.error} />
            <ul className="entity-list">
              {(membersQuery.data ?? []).map((member: MemberOut) => (
                <li key={member.user_id} className="entity-row">
                  <div className="entity-info">
                    <div className="entity-title-row">
                      <strong dir="auto">{member.display_name || member.email}</strong>
                      <span className={`meta-pill ${member.is_active ? "" : "is-muted"}`}>
                        <span
                          className={`status-dot ${member.is_active ? "is-live" : "is-off"}`}
                          aria-hidden="true"
                        />
                        <span>
                          {member.is_active ? t("workspace.statusActive") : t("workspace.statusInactive")}
                        </span>
                      </span>
                    </div>
                    <span className="muted" dir="auto">
                      {member.email}
                    </span>
                  </div>
                  <div className="entity-controls">
                    <select
                      className="select-control"
                      aria-label={`${t("workspace.memberRole")} (${member.email})`}
                      value={member.role}
                      disabled={updateMutation.isPending}
                      onChange={(e) =>
                        updateMutation.mutate({
                          userId: member.user_id,
                          body: { role: e.target.value as RoleValue },
                        })
                      }
                    >
                      {ROLES.map((opt) => (
                        <option key={opt} value={opt}>
                          {opt}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      disabled={updateMutation.isPending}
                      onClick={() =>
                        updateMutation.mutate({
                          userId: member.user_id,
                          body: { is_active: !member.is_active },
                        })
                      }
                    >
                      {member.is_active ? t("workspace.deactivate") : t("workspace.reactivate")}
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>

      <Modal
        open={addOpen}
        onClose={() => setAddOpen(false)}
        title={t("workspace.createMemberHeading")}
        closeLabel={t("modal.close")}
      >
        <div className="stack">
          <ErrorBanner error={createMutation.error} />
          <form className="stack" onSubmit={onAddSubmit}>
            <div className="field">
              <label htmlFor={idEmail}>{t("workspace.memberEmail")}</label>
              <input
                id={idEmail}
                className="input-control"
                type="email"
                required
                disabled={createMutation.isPending}
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor={idName}>{t("workspace.memberDisplayName")}</label>
              <input
                id={idName}
                className="input-control"
                type="text"
                disabled={createMutation.isPending}
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor={idPass}>{t("workspace.memberPassword")}</label>
              <SecretInput
                id={idPass}
                icon={<LockIcon size={16} />}
                showLabel={t("setup.showPassword")}
                hideLabel={t("setup.hidePassword")}
                required
                minLength={12}
                disabled={createMutation.isPending}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor={idRole}>{t("workspace.memberRole")}</label>
              <select
                id={idRole}
                className="select-control"
                disabled={createMutation.isPending}
                value={role}
                onChange={(e) => setRole(e.target.value as RoleValue)}
              >
                {ROLES.map((opt) => (
                  <option key={opt} value={opt}>
                    {opt}
                  </option>
                ))}
              </select>
            </div>
            <div className="modal-actions">
              <button
                type="button"
                className="btn btn-secondary"
                disabled={createMutation.isPending}
                onClick={() => setAddOpen(false)}
              >
                {t("projects.cancel")}
              </button>
              <button type="submit" className="btn btn-primary" disabled={createMutation.isPending}>
                {createMutation.isPending ? t("workspace.memberSubmitting") : t("workspace.memberSubmit")}
              </button>
            </div>
          </form>
        </div>
      </Modal>
    </div>
  );
}

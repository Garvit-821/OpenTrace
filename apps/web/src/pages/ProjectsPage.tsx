import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useEffect, useId, useState } from "react";
import { createProject, listProjects, type ProjectOut, type SessionOut, updateProject } from "../api/client";
import { ErrorBanner } from "../components/ErrorBanner";
import {
  CalendarIcon,
  CheckIcon,
  CodeIcon,
  MoreHorizontalIcon,
  PlusIcon,
  ServerStackIcon,
  ShieldIcon,
  UsersIcon,
} from "../components/Icons";
import { Modal } from "../components/Modal";
import { formatDateTime, t } from "../i18n";

interface ProjectsPageProps {
  session: SessionOut;
}

type ProjectKind = "safety" | "schema" | "rag";

function classifyProject(project: ProjectOut): ProjectKind {
  const haystack = `${project.slug} ${project.name}`.toLowerCase();
  if (/(json|schema|struct|extract|format|code)/.test(haystack)) {
    return "schema";
  }
  if (/(rag|support|chat|assist|qa)/.test(haystack) || project.content_capture_enabled) {
    return "rag";
  }
  return "safety";
}

function ProjectKindGlyph({ kind }: { kind: ProjectKind }) {
  if (kind === "schema") return <CodeIcon size={18} />;
  if (kind === "rag") return <UsersIcon size={18} />;
  return <ShieldIcon size={18} />;
}

export function ProjectsPage({ session }: ProjectsPageProps) {
  const queryClient = useQueryClient();

  // Create modal state
  const [createOpen, setCreateOpen] = useState(false);
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [description, setDescription] = useState("");
  const [createValidationError, setCreateValidationError] = useState<Error | null>(null);

  // Edit modal state
  const [editing, setEditing] = useState<ProjectOut | null>(null);
  const [editName, setEditName] = useState("");
  const [editDescription, setEditDescription] = useState("");
  const [editMinSlice, setEditMinSlice] = useState("30");
  const [editCapture, setEditCapture] = useState(false);
  const [editRemoteJudges, setEditRemoteJudges] = useState(false);
  const [editValidationError, setEditValidationError] = useState<Error | null>(null);

  // Contextual card menu + clipboard notice
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const idName = useId();
  const idSlug = useId();
  const idDescription = useId();
  const idEditName = useId();
  const idEditDesc = useId();
  const idEditSlice = useId();
  const idEditCapture = useId();
  const idEditJudges = useId();

  useEffect(() => {
    document.title = t("page.title", { title: t("projects.title") });
  }, []);

  useEffect(() => {
    if (!openMenuId) return;
    function onWindowClick() {
      setOpenMenuId(null);
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpenMenuId(null);
      }
    }
    window.addEventListener("click", onWindowClick);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("click", onWindowClick);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [openMenuId]);

  useEffect(() => {
    if (!copiedKey) return;
    const timer = window.setTimeout(() => setCopiedKey(null), 1600);
    return () => window.clearTimeout(timer);
  }, [copiedKey]);

  const canWrite = session.scopes.includes("write");
  const isAdmin = session.scopes.includes("admin");

  const projectsQuery = useInfiniteQuery({
    queryKey: ["projects"],
    initialPageParam: null as string | null,
    queryFn: ({ pageParam }) => listProjects({ cursor: pageParam }),
    getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
  });

  const createMutation = useMutation({
    mutationFn: createProject,
    onSuccess: async () => {
      setName("");
      setSlug("");
      setDescription("");
      setCreateOpen(false);
      await queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
  });

  const updateMutation = useMutation({
    mutationFn: ({ id, body }: { id: string; body: Parameters<typeof updateProject>[1] }) =>
      updateProject(id, body),
    onSuccess: async () => {
      setEditing(null);
      await queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
  });

  function openCreateDialog() {
    createMutation.reset();
    setCreateValidationError(null);
    setCreateOpen(true);
  }

  function openEditDialog(project: ProjectOut) {
    updateMutation.reset();
    setEditValidationError(null);
    setEditing(project);
    setEditName(project.name);
    setEditDescription(project.description ?? "");
    setEditMinSlice(String(project.min_slice_sample_count));
    setEditCapture(project.content_capture_enabled);
    setEditRemoteJudges(project.remote_judges_allowed);
    setOpenMenuId(null);
  }

  function onCreateSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmedName = name.trim();
    if (!trimmedName) {
      setCreateValidationError(new Error(t("projects.nameRequired")));
      return;
    }
    setCreateValidationError(null);
    createMutation.mutate({
      name: trimmedName,
      slug: slug.trim() ? slug.trim() : null,
      description: description.trim() ? description.trim() : null,
      content_capture_violation: "drop",
      min_slice_sample_count: 30,
    });
  }

  function onEditSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editing) return;
    const trimmedName = editName.trim();
    if (!trimmedName) {
      setEditValidationError(new Error(t("projects.nameRequired")));
      return;
    }
    setEditValidationError(null);
    const parsedSlice = Number.parseInt(editMinSlice, 10);
    updateMutation.mutate({
      id: editing.id,
      body: {
        name: trimmedName,
        description: editDescription.trim() ? editDescription.trim() : null,
        min_slice_sample_count:
          Number.isFinite(parsedSlice) && parsedSlice >= 1 ? parsedSlice : editing.min_slice_sample_count,
        ...(isAdmin
          ? {
              content_capture_enabled: editCapture,
              remote_judges_allowed: editRemoteJudges,
            }
          : {}),
      },
    });
  }

  async function copyValue(key: string, value: string) {
    setOpenMenuId(null);
    try {
      await navigator.clipboard?.writeText(value);
      setCopiedKey(key);
    } catch {
      // Clipboard API may be unavailable in insecure or mocked test contexts.
    }
  }

  const projects = projectsQuery.data?.pages.flatMap((page) => page.items) ?? [];
  const hasInitialError = projectsQuery.isError && !projectsQuery.data;

  return (
    <div className="stack-lg">
      <div className="page-header">
        <div className="page-header-copy">
          <div className="page-title-row">
            <h1>{t("projects.title")}</h1>
            {projectsQuery.data ? (
              <span className="count-pill">
                {projectsQuery.hasNextPage
                  ? t("projects.countMore", { count: projects.length })
                  : t("projects.count", { count: projects.length })}
              </span>
            ) : null}
          </div>
          <p className="page-subtitle">{t("projects.subtitle")}</p>
        </div>

        {canWrite ? (
          <button type="button" className="btn btn-primary" onClick={openCreateDialog}>
            <PlusIcon size={16} />
            <span>{t("projects.createAction")}</span>
          </button>
        ) : null}
      </div>

      <section aria-label={t("projects.title")}>
        {projectsQuery.isPending ? (
          <div className="project-list" role="status">
            <span className="sr-only">{t("projects.loading")}</span>
            {["sk-1", "sk-2", "sk-3"].map((id) => (
              <div key={id} className="project-card skeleton-card" aria-hidden="true">
                <div className="skeleton skeleton-icon" />
                <div className="skeleton-body">
                  <div className="skeleton skeleton-line skeleton-title" />
                  <div className="skeleton skeleton-line skeleton-desc" />
                  <div className="skeleton-pills">
                    <div className="skeleton skeleton-pill" />
                    <div className="skeleton skeleton-pill" />
                    <div className="skeleton skeleton-pill wide" />
                  </div>
                </div>
              </div>
            ))}
          </div>
        ) : hasInitialError ? (
          <div className="surface-card stack">
            <ErrorBanner error={projectsQuery.error} fallbackKey="projects.loadError" />
            <div>
              <button type="button" className="btn btn-secondary" onClick={() => projectsQuery.refetch()}>
                {t("auth.retry")}
              </button>
            </div>
          </div>
        ) : projects.length === 0 ? (
          <div className="surface-card empty-state">
            <div className="empty-icon">
              <ShieldIcon size={20} />
            </div>
            <h2>{t("projects.emptyTitle")}</h2>
            <p className="muted">{t("projects.emptyBody")}</p>
            {canWrite ? (
              <button type="button" className="btn btn-primary" onClick={openCreateDialog}>
                <PlusIcon size={16} />
                <span>{t("projects.createAction")}</span>
              </button>
            ) : null}
          </div>
        ) : (
          <div className="stack">
            <ul className="project-list">
              {projects.map((project) => {
                const kind = classifyProject(project);
                const menuOpen = openMenuId === project.id;
                const isCopiedSlug = copiedKey === `slug:${project.id}`;
                const isCopiedId = copiedKey === `id:${project.id}`;

                return (
                  <li key={project.id} className="project-card">
                    <div className={`project-kind-icon kind-${kind}`} aria-hidden="true">
                      <ProjectKindGlyph kind={kind} />
                    </div>

                    <div className="project-body">
                      <div className="project-top-row">
                        <div className="project-heading">
                          <strong className="project-name" dir="auto">
                            {project.name}
                          </strong>
                          <span className="project-slug mono" dir="auto">
                            {project.slug}
                          </span>
                        </div>

                        <div className="project-actions">
                          {isCopiedSlug || isCopiedId ? (
                            <span className="copied-badge" role="status">
                              <CheckIcon size={12} />
                              <span>{t("projects.copied")}</span>
                            </span>
                          ) : null}
                          <button
                            type="button"
                            className="icon-btn"
                            aria-label={t("projects.actionsMenu", { name: project.name })}
                            aria-haspopup="menu"
                            aria-expanded={menuOpen}
                            onClick={(e) => {
                              e.stopPropagation();
                              setOpenMenuId(menuOpen ? null : project.id);
                            }}
                          >
                            <MoreHorizontalIcon size={16} />
                          </button>

                          {menuOpen ? (
                            <div
                              className="context-menu"
                              role="menu"
                              onClick={(e) => e.stopPropagation()}
                              onKeyDown={(e) => e.stopPropagation()}
                            >
                              {canWrite ? (
                                <button
                                  type="button"
                                  className="context-menu-item"
                                  role="menuitem"
                                  onClick={() => openEditDialog(project)}
                                >
                                  {t("projects.editAction")}
                                </button>
                              ) : null}
                              <button
                                type="button"
                                className="context-menu-item"
                                role="menuitem"
                                onClick={() => void copyValue(`slug:${project.id}`, project.slug)}
                              >
                                {t("projects.copySlug")}
                              </button>
                              <button
                                type="button"
                                className="context-menu-item"
                                role="menuitem"
                                onClick={() => void copyValue(`id:${project.id}`, project.id)}
                              >
                                {t("projects.copyId")}
                              </button>
                            </div>
                          ) : null}
                        </div>
                      </div>

                      {project.description ? (
                        <p className="project-desc" dir="auto">
                          {project.description}
                        </p>
                      ) : null}

                      <div className="meta-pill-row">
                        <span className="meta-pill">
                          <span
                            className={`status-dot ${project.content_capture_enabled ? "is-live" : "is-meta"}`}
                            aria-hidden="true"
                          />
                          <span>
                            {project.content_capture_enabled
                              ? t("projects.captureEnabled")
                              : t("projects.captureDisabled")}
                          </span>
                        </span>
                        <span className="meta-pill">
                          <ServerStackIcon size={13} />
                          <span>
                            {project.remote_judges_allowed
                              ? t("projects.remoteJudgesEnabled")
                              : t("projects.remoteJudgesDisabled")}
                          </span>
                        </span>
                        <span className="meta-pill">
                          <CalendarIcon size={13} />
                          <span>{t("projects.createdAt", { date: formatDateTime(project.created_at) })}</span>
                        </span>
                      </div>
                    </div>
                  </li>
                );
              })}
            </ul>

            {projectsQuery.isFetchNextPageError ? (
              <div className="stack">
                <ErrorBanner error={projectsQuery.error} fallbackKey="projects.loadError" />
                <div>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    disabled={projectsQuery.isFetchingNextPage}
                    onClick={() => projectsQuery.fetchNextPage()}
                  >
                    {t("auth.retry")}
                  </button>
                </div>
              </div>
            ) : projectsQuery.hasNextPage ? (
              <div>
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={projectsQuery.isFetchingNextPage}
                  onClick={() => projectsQuery.fetchNextPage()}
                >
                  {projectsQuery.isFetchingNextPage ? t("projects.loadingMore") : t("projects.loadMore")}
                </button>
              </div>
            ) : null}
          </div>
        )}
      </section>

      <Modal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title={t("projects.createHeading")}
        subtitle={t("projects.createSubtitle")}
        closeLabel={t("modal.close")}
      >
        <div className="stack">
          <ErrorBanner error={createValidationError ?? createMutation.error} />
          <form className="stack" onSubmit={onCreateSubmit}>
            <div className="field">
              <label htmlFor={idName}>{t("projects.nameLabel")}</label>
              <input
                id={idName}
                className="input-control"
                type="text"
                placeholder={t("projects.namePlaceholder")}
                required
                disabled={createMutation.isPending}
                value={name}
                onChange={(e) => {
                  setCreateValidationError(null);
                  setName(e.target.value);
                }}
              />
            </div>
            <div className="field">
              <label htmlFor={idSlug}>{t("projects.slugLabel")}</label>
              <input
                id={idSlug}
                className="input-control mono"
                type="text"
                placeholder={t("projects.slugPlaceholder")}
                disabled={createMutation.isPending}
                value={slug}
                onChange={(e) => setSlug(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor={idDescription}>{t("projects.descriptionLabel")}</label>
              <textarea
                id={idDescription}
                className="input-control textarea-control"
                rows={3}
                placeholder={t("projects.descriptionPlaceholder")}
                disabled={createMutation.isPending}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
              />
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
                {createMutation.isPending ? t("projects.creating") : t("projects.createSubmit")}
              </button>
            </div>
          </form>
        </div>
      </Modal>

      <Modal
        open={editing !== null}
        onClose={() => setEditing(null)}
        title={t("projects.editHeading")}
        subtitle={t("projects.editSubtitle")}
        closeLabel={t("modal.close")}
      >
        <div className="stack">
          <ErrorBanner error={editValidationError ?? updateMutation.error} />
          <form className="stack" onSubmit={onEditSubmit}>
            <div className="field">
              <label htmlFor={idEditName}>{t("projects.nameLabel")}</label>
              <input
                id={idEditName}
                className="input-control"
                type="text"
                required
                disabled={updateMutation.isPending}
                value={editName}
                onChange={(e) => {
                  setEditValidationError(null);
                  setEditName(e.target.value);
                }}
              />
            </div>
            <div className="field">
              <label htmlFor={idEditDesc}>{t("projects.descriptionLabel")}</label>
              <textarea
                id={idEditDesc}
                className="input-control textarea-control"
                rows={3}
                disabled={updateMutation.isPending}
                value={editDescription}
                onChange={(e) => setEditDescription(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor={idEditSlice}>{t("projects.minSliceLabel")}</label>
              <input
                id={idEditSlice}
                className="input-control"
                type="number"
                min={1}
                max={100000}
                required
                disabled={updateMutation.isPending}
                value={editMinSlice}
                onChange={(e) => setEditMinSlice(e.target.value)}
              />
            </div>
            {isAdmin ? (
              <div className="checkbox-stack">
                <label className="checkbox-row" htmlFor={idEditCapture}>
                  <input
                    id={idEditCapture}
                    type="checkbox"
                    disabled={updateMutation.isPending}
                    checked={editCapture}
                    onChange={(e) => setEditCapture(e.target.checked)}
                  />
                  <div>
                    <div className="checkbox-title">{t("projects.captureLabel")}</div>
                    <div className="field-hint">{t("projects.captureHint")}</div>
                  </div>
                </label>
                <label className="checkbox-row" htmlFor={idEditJudges}>
                  <input
                    id={idEditJudges}
                    type="checkbox"
                    disabled={updateMutation.isPending}
                    checked={editRemoteJudges}
                    onChange={(e) => setEditRemoteJudges(e.target.checked)}
                  />
                  <div>
                    <div className="checkbox-title">{t("projects.remoteJudgesLabel")}</div>
                    <div className="field-hint">{t("projects.remoteJudgesHint")}</div>
                  </div>
                </label>
              </div>
            ) : null}
            <div className="modal-actions">
              <button
                type="button"
                className="btn btn-secondary"
                disabled={updateMutation.isPending}
                onClick={() => setEditing(null)}
              >
                {t("projects.cancel")}
              </button>
              <button type="submit" className="btn btn-primary" disabled={updateMutation.isPending}>
                {updateMutation.isPending ? t("projects.saving") : t("projects.saveSubmit")}
              </button>
            </div>
          </form>
        </div>
      </Modal>
    </div>
  );
}

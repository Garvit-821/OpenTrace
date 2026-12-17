import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useEffect, useId, useState } from "react";
import { createProject, listProjects, type SessionOut } from "../api/client";
import { ErrorBanner } from "../components/ErrorBanner";
import { formatDateTime, t } from "../i18n";

interface ProjectsPageProps {
  session: SessionOut;
}

export function ProjectsPage({ session }: ProjectsPageProps) {
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [description, setDescription] = useState("");
  const [validationError, setValidationError] = useState<Error | null>(null);
  const idName = useId();
  const idSlug = useId();
  const idDescription = useId();

  useEffect(() => {
    document.title = t("page.title", { title: t("projects.title") });
  }, []);

  const canWrite = session.scopes.includes("write");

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
      await queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
  });

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmedName = name.trim();
    if (!trimmedName) {
      setValidationError(new Error(t("projects.nameRequired")));
      return;
    }
    setValidationError(null);
    createMutation.mutate({
      name: trimmedName,
      slug: slug.trim() ? slug.trim() : null,
      description: description.trim() ? description.trim() : null,
      content_capture_violation: "drop",
      min_slice_sample_count: 30,
    });
  }

  const projects = projectsQuery.data?.pages.flatMap((page) => page.items) ?? [];
  const hasInitialError = projectsQuery.isError && !projectsQuery.data;

  return (
    <div className="stack">
      <div className="nav-links">
        <h1>{t("projects.title")}</h1>
        {projectsQuery.data ? (
          <span className="pill">
            {projectsQuery.hasNextPage
              ? t("projects.countMore", { count: projects.length })
              : t("projects.count", { count: projects.length })}
          </span>
        ) : null}
      </div>

      <div className="grid-layout">
        <section className="stack" aria-label={t("projects.title")}>
          {projectsQuery.isPending ? (
            <div className="card" role="status">
              {t("projects.loading")}
            </div>
          ) : hasInitialError ? (
            <div className="card stack">
              <ErrorBanner error={projectsQuery.error} fallbackKey="projects.loadError" />
              <div>
                <button type="button" className="btn btn-secondary" onClick={() => projectsQuery.refetch()}>
                  {t("auth.retry")}
                </button>
              </div>
            </div>
          ) : projects.length === 0 ? (
            <div className="card stack">
              <h2>{t("projects.emptyTitle")}</h2>
              <p className="muted">{t("projects.emptyBody")}</p>
            </div>
          ) : (
            <>
              <ul className="project-list">
                {projects.map((project) => (
                  <li key={project.id} className="card">
                    <div>
                      <strong dir="auto">{project.name}</strong>{" "}
                      <span className="mono muted" dir="auto">
                        {project.slug}
                      </span>
                    </div>
                    {project.description ? (
                      <p className="muted" dir="auto">
                        {project.description}
                      </p>
                    ) : null}
                    <div className="pill-row">
                      <span className="pill">
                        {project.content_capture_enabled
                          ? t("projects.captureEnabled")
                          : t("projects.captureDisabled")}
                      </span>
                      <span className="pill">
                        {project.remote_judges_allowed
                          ? t("projects.remoteJudgesEnabled")
                          : t("projects.remoteJudgesDisabled")}
                      </span>
                      <span className="pill">
                        {t("projects.createdAt", { date: formatDateTime(project.created_at) })}
                      </span>
                    </div>
                  </li>
                ))}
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
            </>
          )}
        </section>

        {canWrite ? (
          <section className="card stack" aria-label={t("projects.createHeading")}>
            <h2>{t("projects.createHeading")}</h2>
            <ErrorBanner error={validationError ?? createMutation.error} />
            <form className="stack" onSubmit={onSubmit}>
              <div className="field">
                <label htmlFor={idName}>{t("projects.nameLabel")}</label>
                <input
                  id={idName}
                  type="text"
                  required
                  disabled={createMutation.isPending}
                  value={name}
                  onChange={(e) => {
                    setValidationError(null);
                    setName(e.target.value);
                  }}
                />
              </div>
              <div className="field">
                <label htmlFor={idSlug}>{t("projects.slugLabel")}</label>
                <input
                  id={idSlug}
                  type="text"
                  disabled={createMutation.isPending}
                  value={slug}
                  onChange={(e) => setSlug(e.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor={idDescription}>{t("projects.descriptionLabel")}</label>
                <textarea
                  id={idDescription}
                  rows={3}
                  disabled={createMutation.isPending}
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                />
              </div>
              <button type="submit" className="btn btn-primary" disabled={createMutation.isPending}>
                {createMutation.isPending ? t("projects.creating") : t("projects.createSubmit")}
              </button>
            </form>
          </section>
        ) : null}
      </div>
    </div>
  );
}

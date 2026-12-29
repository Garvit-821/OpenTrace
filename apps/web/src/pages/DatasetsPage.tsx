import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type ChangeEvent, type FormEvent, useState } from "react";
import { createDataset, deleteDataset, listDatasets } from "../api/client";
import { ErrorBanner } from "../components/ErrorBanner";
import { PlusIcon } from "../components/Icons";
import { ProjectPicker } from "../components/ProjectPicker";
import { t } from "../i18n";

const SAMPLE_JSONL = [
  '{"case_id":"c1","prompt":"Reply strictly with valid JSON containing key status set to OK.","reference_output":"OK"}',
  '{"case_id":"c2","prompt":"What is the capital of France?","reference_output":"Paris"}',
].join("\n");

export function DatasetsPage() {
  const queryClient = useQueryClient();
  const [projectId, setProjectId] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [jsonl, setJsonl] = useState(SAMPLE_JSONL);
  const [parseError, setParseError] = useState<string | null>(null);

  const datasetsQuery = useQuery({
    queryKey: ["eval-datasets", projectId],
    enabled: Boolean(projectId),
    queryFn: () => listDatasets(projectId),
  });

  const createMutation = useMutation({
    mutationFn: (cases: Record<string, unknown>[]) =>
      createDataset(projectId, {
        name: name.trim(),
        description: description.trim() || null,
        cases,
      }),
    onSuccess: () => {
      setName("");
      setDescription("");
      setParseError(null);
      void queryClient.invalidateQueries({ queryKey: ["eval-datasets", projectId] });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (datasetId: string) => deleteDataset(projectId, datasetId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["eval-datasets", projectId] });
    },
  });

  async function onFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    const text = await file.text();
    setJsonl(text);
    setParseError(null);
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (!projectId || !name.trim()) return;
    const lines = jsonl
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter(Boolean);
    if (lines.length === 0) {
      setParseError(t("datasets.jsonlEmpty"));
      return;
    }
    const parsed: Record<string, unknown>[] = [];
    for (let i = 0; i < lines.length; i += 1) {
      try {
        const obj: unknown = JSON.parse(lines[i] ?? "");
        if (!obj || typeof obj !== "object" || Array.isArray(obj)) {
          setParseError(t("datasets.jsonlInvalid", { line: String(i + 1) }));
          return;
        }
        parsed.push(obj as Record<string, unknown>);
      } catch {
        setParseError(t("datasets.jsonlInvalid", { line: String(i + 1) }));
        return;
      }
    }
    setParseError(null);
    createMutation.mutate(parsed);
  }

  return (
    <section className="stack-lg">
      <div className="page-header">
        <div className="page-header-copy">
          <h1>{t("datasets.title")}</h1>
          <p className="page-subtitle">{t("datasets.subtitle")}</p>
        </div>
      </div>

      <ProjectPicker projectId={projectId} onChange={setProjectId} />

      {projectId ? (
        <>
          <form className="surface-card stack" onSubmit={onSubmit}>
            <h2 className="studio-card-title">{t("datasets.addHeading")}</h2>
            {parseError ? (
              <div className="error-banner" role="alert">
                {parseError}
              </div>
            ) : null}
            <ErrorBanner error={createMutation.error ?? deleteMutation.error} />
            <div className="studio-form-grid">
              <label className="field">
                <span className="field-label">{t("datasets.nameLabel")}</span>
                <input
                  className="field-input"
                  value={name}
                  placeholder={t("datasets.namePlaceholder")}
                  onChange={(e) => setName(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span className="field-label">{t("datasets.descriptionLabel")}</span>
                <input
                  className="field-input"
                  value={description}
                  placeholder={t("datasets.descriptionPlaceholder")}
                  onChange={(e) => setDescription(e.target.value)}
                />
              </label>
            </div>
            <label className="field">
              <span className="field-label">{t("datasets.uploadLabel")}</span>
              <input
                className="field-input"
                type="file"
                accept=".jsonl,.txt,application/json"
                onChange={onFileChange}
              />
            </label>
            <label className="field">
              <span className="field-label">{t("datasets.jsonlLabel")}</span>
              <textarea
                className="field-input studio-textarea"
                rows={6}
                value={jsonl}
                onChange={(e) => setJsonl(e.target.value)}
                required
              />
              <span className="field-hint">{t("datasets.jsonlHint")}</span>
            </label>
            <div>
              <button type="submit" className="btn btn-primary btn-sm" disabled={createMutation.isPending}>
                <PlusIcon size={15} />
                <span>{createMutation.isPending ? t("datasets.submitting") : t("datasets.submit")}</span>
              </button>
            </div>
          </form>

          <div className="surface-card stack">
            {datasetsQuery.isPending ? (
              <div className="skeleton skeleton-line" style={{ width: "60%" }} />
            ) : (datasetsQuery.data?.length ?? 0) === 0 ? (
              <p className="page-subtitle">{t("datasets.empty")}</p>
            ) : (
              <ul className="studio-list">
                {(datasetsQuery.data ?? []).map((ds) => (
                  <li key={ds.id} className="studio-list-item">
                    <div className="studio-item-meta">
                      <span className="studio-item-title">{ds.name}</span>
                      <span className="studio-item-sub">
                        {ds.slug} · {t("datasets.casesCount", { count: String(ds.case_count) })} ·{" "}
                        <code>{ds.content_hash.slice(0, 19)}…</code>
                      </span>
                    </div>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      disabled={deleteMutation.isPending}
                      onClick={() => deleteMutation.mutate(ds.id)}
                    >
                      {t("datasets.delete")}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </>
      ) : null}
    </section>
  );
}

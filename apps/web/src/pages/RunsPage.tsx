import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useEffect, useState } from "react";
import { createRun, getRun, listDatasets, listEvalModels, listEvaluators, listRuns } from "../api/client";
import { ErrorBanner } from "../components/ErrorBanner";
import { PlayIcon } from "../components/Icons";
import { ProjectPicker } from "../components/ProjectPicker";
import { t } from "../i18n";

export function RunsPage() {
  const queryClient = useQueryClient();
  const [projectId, setProjectId] = useState("");
  const [name, setName] = useState("");
  const [datasetId, setDatasetId] = useState("");
  const [modelId, setModelId] = useState("");
  const [selectedEvs, setSelectedEvs] = useState<string[]>(["json_valid"]);
  const [configText, setConfigText] = useState("{}");
  const [configError, setConfigError] = useState<string | null>(null);
  const [expandedRunId, setExpandedRunId] = useState<string | null>(null);

  const evaluatorsQuery = useQuery({
    queryKey: ["evaluators"],
    queryFn: listEvaluators,
  });
  const datasetsQuery = useQuery({
    queryKey: ["eval-datasets", projectId],
    enabled: Boolean(projectId),
    queryFn: () => listDatasets(projectId),
  });
  const modelsQuery = useQuery({
    queryKey: ["eval-models", projectId],
    enabled: Boolean(projectId),
    queryFn: () => listEvalModels(projectId),
  });
  const runsQuery = useQuery({
    queryKey: ["eval-runs", projectId],
    enabled: Boolean(projectId),
    queryFn: () => listRuns(projectId),
  });
  const runDetailQuery = useQuery({
    queryKey: ["eval-run-detail", projectId, expandedRunId],
    enabled: Boolean(projectId && expandedRunId),
    queryFn: () => getRun(projectId, expandedRunId ?? ""),
  });

  useEffect(() => {
    if (!datasetId && datasetsQuery.data?.[0]) setDatasetId(datasetsQuery.data[0].id);
  }, [datasetId, datasetsQuery.data]);
  useEffect(() => {
    if (!modelId && modelsQuery.data?.[0]) setModelId(modelsQuery.data[0].id);
  }, [modelId, modelsQuery.data]);

  const createMutation = useMutation({
    mutationFn: (cfg: Record<string, unknown>) =>
      createRun(projectId, {
        name: name.trim(),
        dataset_id: datasetId,
        model_id: modelId,
        evaluators: selectedEvs.map((evName) => ({ name: evName, config: cfg })),
      }),
    onSuccess: (created) => {
      setName("");
      setExpandedRunId(created.id);
      void queryClient.invalidateQueries({ queryKey: ["eval-runs", projectId] });
    },
  });

  function toggleEvaluator(evName: string) {
    setSelectedEvs((prev) =>
      prev.includes(evName) ? prev.filter((item) => item !== evName) : [...prev, evName],
    );
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (!projectId || !datasetId || !modelId || !name.trim() || selectedEvs.length === 0) return;
    let parsedCfg: Record<string, unknown> = {};
    try {
      const raw: unknown = JSON.parse(configText.trim() || "{}");
      if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
        setConfigError(t("runs.configInvalid"));
        return;
      }
      parsedCfg = raw as Record<string, unknown>;
    } catch {
      setConfigError(t("runs.configInvalid"));
      return;
    }
    setConfigError(null);
    createMutation.mutate(parsedCfg);
  }

  const hasPrereqs = (datasetsQuery.data?.length ?? 0) > 0 && (modelsQuery.data?.length ?? 0) > 0;

  return (
    <section className="stack-lg">
      <div className="page-header">
        <div className="page-header-copy">
          <h1>{t("runs.title")}</h1>
          <p className="page-subtitle">{t("runs.subtitle")}</p>
        </div>
      </div>

      <ProjectPicker projectId={projectId} onChange={setProjectId} />

      {projectId ? (
        <>
          <form className="surface-card stack" onSubmit={onSubmit}>
            <h2 className="studio-card-title">{t("runs.createHeading")}</h2>
            {!hasPrereqs && !datasetsQuery.isPending && !modelsQuery.isPending ? (
              <p className="page-subtitle">{t("runs.missingPrereqs")}</p>
            ) : null}
            {configError ? (
              <div className="error-banner" role="alert">
                {configError}
              </div>
            ) : null}
            <ErrorBanner error={createMutation.error} />
            <div className="studio-form-grid">
              <label className="field">
                <span className="field-label">{t("runs.nameLabel")}</span>
                <input
                  className="field-input"
                  value={name}
                  placeholder={t("runs.namePlaceholder")}
                  onChange={(e) => setName(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span className="field-label">{t("runs.datasetLabel")}</span>
                <select
                  className="field-input"
                  value={datasetId}
                  onChange={(e) => setDatasetId(e.target.value)}
                >
                  {(datasetsQuery.data ?? []).map((ds) => (
                    <option key={ds.id} value={ds.id}>
                      {ds.name} ({ds.case_count})
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span className="field-label">{t("runs.modelLabel")}</span>
                <select className="field-input" value={modelId} onChange={(e) => setModelId(e.target.value)}>
                  {(modelsQuery.data ?? []).map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.name} ({m.model_identifier})
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span className="field-label">{t("runs.configLabel")}</span>
                <input
                  className="field-input"
                  value={configText}
                  onChange={(e) => setConfigText(e.target.value)}
                />
              </label>
            </div>
            <div className="field">
              <span className="field-label">{t("runs.evaluatorLabel")}</span>
              <div className="studio-chip-row">
                {(evaluatorsQuery.data ?? []).map((ev) => {
                  const active = selectedEvs.includes(ev.name);
                  return (
                    <button
                      key={ev.name}
                      type="button"
                      className={`studio-chip-btn ${active ? "is-active" : ""}`}
                      onClick={() => toggleEvaluator(ev.name)}
                    >
                      {ev.name}
                    </button>
                  );
                })}
              </div>
            </div>
            <div>
              <button
                type="submit"
                className="btn btn-primary btn-sm"
                disabled={!hasPrereqs || selectedEvs.length === 0 || createMutation.isPending}
              >
                <PlayIcon size={15} />
                <span>{createMutation.isPending ? t("runs.submitting") : t("runs.submit")}</span>
              </button>
            </div>
          </form>

          <div className="surface-card stack">
            {runsQuery.isPending ? (
              <div className="skeleton skeleton-line" style={{ width: "60%" }} />
            ) : (runsQuery.data?.length ?? 0) === 0 ? (
              <p className="page-subtitle">{t("runs.empty")}</p>
            ) : (
              <ul className="studio-list">
                {(runsQuery.data ?? []).map((run) => {
                  const summary = run.summary as {
                    pass_rate?: number;
                    passed_cases?: number;
                    total_cases?: number;
                    avg_latency_ms?: number | null;
                  };
                  const pct = Math.round((summary.pass_rate ?? 0) * 100);
                  const isOpen = expandedRunId === run.id;
                  return (
                    <li key={run.id} className="studio-run-card">
                      <div className="studio-list-item">
                        <div className="studio-item-meta">
                          <span className="studio-item-title">{run.name}</span>
                          <span className="studio-item-sub">
                            {run.model_identifier} · {run.dataset_name} ·{" "}
                            {t("runs.passedSummary", {
                              passed: String(summary.passed_cases ?? 0),
                              total: String(summary.total_cases ?? 0),
                            })}
                            {summary.avg_latency_ms != null
                              ? ` · ${t("runs.avgLatency", { ms: String(summary.avg_latency_ms) })}`
                              : ""}
                          </span>
                        </div>
                        <div className="studio-row-actions">
                          <span className="meta-pill">
                            <span className={`status-dot ${pct === 100 ? "is-live" : "is-meta"}`} />
                            {t("runs.passRate", { rate: String(pct) })}
                          </span>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => setExpandedRunId(isOpen ? null : run.id)}
                          >
                            {isOpen ? t("runs.hide") : t("runs.inspect")}
                          </button>
                        </div>
                      </div>
                      {isOpen && runDetailQuery.data?.id === run.id ? (
                        <div className="studio-detail-list">
                          {(runDetailQuery.data.results as Array<Record<string, unknown>>).map((row) => (
                            <div key={String(row.case_id)} className="studio-case-row">
                              <div className="studio-row-between">
                                <strong>{String(row.case_id)}</strong>
                                <span className={`meta-pill ${row.passed ? "" : "is-muted"}`}>
                                  <span className={`status-dot ${row.passed ? "is-live" : "is-off"}`} />
                                  {row.passed ? t("runs.passed") : t("runs.failed")}
                                </span>
                              </div>
                              <p className="studio-item-sub">{String(row.prompt ?? "")}</p>
                              <pre className="studio-pre">
                                {row.output_text != null ? String(row.output_text) : t("runs.noOutput")}
                              </pre>
                            </div>
                          ))}
                        </div>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </>
      ) : null}
    </section>
  );
}

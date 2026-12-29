import { useMutation, useQuery } from "@tanstack/react-query";
import { type FormEvent, useEffect, useState } from "react";
import { compareRuns, listRuns } from "../api/client";
import { ErrorBanner } from "../components/ErrorBanner";
import { CompareIcon } from "../components/Icons";
import { ProjectPicker } from "../components/ProjectPicker";
import { t } from "../i18n";

function formatPct(value: number | null): string {
  return value === null ? "—" : `${Math.round(value * 100)}%`;
}

function formatDelta(value: number | null): string {
  if (value === null) return "—";
  const pct = Math.round(value * 100);
  return pct > 0 ? `+${pct}%` : `${pct}%`;
}

export function ComparePage() {
  const [projectId, setProjectId] = useState("");
  const [baselineId, setBaselineId] = useState("");
  const [candidateId, setCandidateId] = useState("");

  const runsQuery = useQuery({
    queryKey: ["eval-runs", projectId],
    enabled: Boolean(projectId),
    queryFn: () => listRuns(projectId),
  });

  useEffect(() => {
    const runs = runsQuery.data ?? [];
    if (!baselineId && runs[1]) setBaselineId(runs[1].id);
    if (!candidateId && runs[0]) setCandidateId(runs[0].id);
  }, [baselineId, candidateId, runsQuery.data]);

  const compareMutation = useMutation({
    mutationFn: () => compareRuns(projectId, baselineId, candidateId),
  });

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (!projectId || !baselineId || !candidateId) return;
    compareMutation.mutate();
  }

  const runs = runsQuery.data ?? [];

  return (
    <section className="stack-lg">
      <div className="page-header">
        <div className="page-header-copy">
          <h1>{t("compare.title")}</h1>
          <p className="page-subtitle">{t("compare.subtitle")}</p>
        </div>
      </div>

      <ProjectPicker projectId={projectId} onChange={setProjectId} />

      {projectId ? (
        <>
          <form className="surface-card stack" onSubmit={onSubmit}>
            {runs.length < 2 && !runsQuery.isPending ? (
              <p className="page-subtitle">{t("compare.needTwoRuns")}</p>
            ) : null}
            <ErrorBanner error={compareMutation.error} />
            <div className="studio-form-grid">
              <label className="field">
                <span className="field-label">{t("compare.baselineLabel")}</span>
                <select
                  className="field-input"
                  value={baselineId}
                  onChange={(e) => setBaselineId(e.target.value)}
                >
                  {runs.map((run) => (
                    <option key={run.id} value={run.id}>
                      {run.name} ({run.model_identifier})
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span className="field-label">{t("compare.candidateLabel")}</span>
                <select
                  className="field-input"
                  value={candidateId}
                  onChange={(e) => setCandidateId(e.target.value)}
                >
                  {runs.map((run) => (
                    <option key={run.id} value={run.id}>
                      {run.name} ({run.model_identifier})
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <div>
              <button
                type="submit"
                className="btn btn-primary btn-sm"
                disabled={runs.length < 2 || !baselineId || !candidateId || compareMutation.isPending}
              >
                <CompareIcon size={15} />
                <span>{compareMutation.isPending ? t("compare.submitting") : t("compare.submit")}</span>
              </button>
            </div>
          </form>

          {compareMutation.data ? (
            <div className="stack-lg">
              <div className="surface-card stack">
                <div className="studio-row-between">
                  <h2 className="studio-card-title">{t("compare.metricsHeading")}</h2>
                  <span className={`meta-pill ${compareMutation.data.has_regression ? "is-muted" : ""}`}>
                    <span
                      className={`status-dot ${compareMutation.data.has_regression ? "is-off" : "is-live"}`}
                    />
                    {compareMutation.data.has_regression
                      ? t("compare.regressionDetected")
                      : t("compare.noRegressions")}
                  </span>
                </div>
                <table className="studio-table">
                  <thead>
                    <tr>
                      <th>{t("compare.colMetric")}</th>
                      <th>{t("compare.colBaseline")}</th>
                      <th>{t("compare.colCandidate")}</th>
                      <th>{t("compare.colDelta")}</th>
                      <th>{t("compare.colStatus")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {compareMutation.data.metric_deltas.map((row) => (
                      <tr key={row.metric_key}>
                        <td>{row.metric_key}</td>
                        <td>{formatPct(row.baseline_pass_rate)}</td>
                        <td>{formatPct(row.candidate_pass_rate)}</td>
                        <td>{formatDelta(row.delta_pass_rate)}</td>
                        <td>
                          {row.status === "improved"
                            ? t("compare.statusImproved")
                            : row.status === "regressed"
                              ? t("compare.statusRegressed")
                              : row.status === "unchanged"
                                ? t("compare.statusUnchanged")
                                : t("compare.statusMissing")}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="surface-card stack">
                <h2 className="studio-card-title">{t("compare.casesHeading")}</h2>
                {compareMutation.data.case_diffs.map((diff) => (
                  <div key={diff.case_id} className="studio-case-row">
                    <div className="studio-row-between">
                      <strong>{diff.case_id}</strong>
                      <span className={`meta-pill ${diff.change === "regressed" ? "is-muted" : ""}`}>
                        {diff.change}
                      </span>
                    </div>
                    <p className="studio-item-sub">{diff.prompt}</p>
                    <div className="studio-diff-grid">
                      <pre className="studio-pre">{diff.baseline_output ?? t("runs.noOutput")}</pre>
                      <pre className="studio-pre">{diff.candidate_output ?? t("runs.noOutput")}</pre>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ) : null}
        </>
      ) : null}
    </section>
  );
}

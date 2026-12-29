import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { createEvalModel, deleteEvalModel, discoverOllamaModels, listEvalModels } from "../api/client";
import { ErrorBanner } from "../components/ErrorBanner";
import { CpuIcon, PlusIcon } from "../components/Icons";
import { ProjectPicker } from "../components/ProjectPicker";
import { t } from "../i18n";

export function ModelsPage() {
  const queryClient = useQueryClient();
  const [projectId, setProjectId] = useState("");
  const [name, setName] = useState("");
  const [providerType, setProviderType] = useState<"ollama" | "openai_compatible" | "fake">("ollama");
  const [modelIdentifier, setModelIdentifier] = useState("");
  const [endpointUrl, setEndpointUrl] = useState("");

  const modelsQuery = useQuery({
    queryKey: ["eval-models", projectId],
    enabled: Boolean(projectId),
    queryFn: () => listEvalModels(projectId),
  });

  const discoverMutation = useMutation({
    mutationFn: () => discoverOllamaModels(),
  });

  const createMutation = useMutation({
    mutationFn: (payload: {
      name: string;
      provider_type: "ollama" | "openai_compatible" | "fake";
      model_identifier: string;
      endpoint_url?: string | null;
    }) => createEvalModel(projectId, payload),
    onSuccess: () => {
      setName("");
      setModelIdentifier("");
      setEndpointUrl("");
      void queryClient.invalidateQueries({ queryKey: ["eval-models", projectId] });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (modelId: string) => deleteEvalModel(projectId, modelId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["eval-models", projectId] });
    },
  });

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (!projectId || !name.trim() || !modelIdentifier.trim()) return;
    createMutation.mutate({
      name: name.trim(),
      provider_type: providerType,
      model_identifier: modelIdentifier.trim(),
      endpoint_url: endpointUrl.trim() || null,
    });
  }

  return (
    <section className="stack-lg">
      <div className="page-header">
        <div className="page-header-copy">
          <h1>{t("models.title")}</h1>
          <p className="page-subtitle">{t("models.subtitle")}</p>
        </div>
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          disabled={discoverMutation.isPending}
          onClick={() => discoverMutation.mutate()}
        >
          <CpuIcon size={15} />
          <span>{discoverMutation.isPending ? t("models.discovering") : t("models.discoverAction")}</span>
        </button>
      </div>

      <ProjectPicker projectId={projectId} onChange={setProjectId} />

      {discoverMutation.data ? (
        <div className="surface-card stack">
          <div className="studio-row-between">
            <h2 className="studio-card-title">{t("models.discoverHeading")}</h2>
            <span className={`meta-pill ${discoverMutation.data.available ? "" : "is-muted"}`}>
              <span className={`status-dot ${discoverMutation.data.available ? "is-live" : "is-off"}`} />
              {discoverMutation.data.detail}
            </span>
          </div>
          {discoverMutation.data.models.length > 0 ? (
            <ul className="studio-list">
              {discoverMutation.data.models.map((item) => (
                <li key={item.name} className="studio-list-item">
                  <div className="studio-item-meta">
                    <span className="studio-item-title">{item.name}</span>
                    <span className="studio-item-sub">
                      {[item.parameter_size, item.quantization_level, item.family]
                        .filter(Boolean)
                        .join(" · ")}
                    </span>
                  </div>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    disabled={!projectId || createMutation.isPending}
                    onClick={() =>
                      createMutation.mutate({
                        name: `${item.name} (Ollama)`,
                        provider_type: "ollama",
                        model_identifier: item.name,
                        endpoint_url: discoverMutation.data?.endpoint_url ?? null,
                      })
                    }
                  >
                    {t("models.discoverUse")}
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}

      {projectId ? (
        <>
          <form className="surface-card stack" onSubmit={onSubmit}>
            <h2 className="studio-card-title">{t("models.addHeading")}</h2>
            <ErrorBanner error={createMutation.error ?? discoverMutation.error ?? deleteMutation.error} />
            <div className="studio-form-grid">
              <label className="field">
                <span className="field-label">{t("models.nameLabel")}</span>
                <input
                  className="field-input"
                  value={name}
                  placeholder={t("models.namePlaceholder")}
                  onChange={(e) => setName(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span className="field-label">{t("models.providerLabel")}</span>
                <select
                  className="field-input"
                  value={providerType}
                  onChange={(e) => setProviderType(e.target.value as "ollama" | "openai_compatible" | "fake")}
                >
                  <option value="ollama">{t("models.providerOllama")}</option>
                  <option value="openai_compatible">{t("models.providerOpenAi")}</option>
                  <option value="fake">{t("models.providerFake")}</option>
                </select>
              </label>
              <label className="field">
                <span className="field-label">{t("models.identifierLabel")}</span>
                <input
                  className="field-input"
                  value={modelIdentifier}
                  placeholder={t("models.identifierPlaceholder")}
                  onChange={(e) => setModelIdentifier(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span className="field-label">{t("models.endpointLabel")}</span>
                <input
                  className="field-input"
                  value={endpointUrl}
                  placeholder={t("models.endpointPlaceholder")}
                  onChange={(e) => setEndpointUrl(e.target.value)}
                />
              </label>
            </div>
            <div>
              <button type="submit" className="btn btn-primary btn-sm" disabled={createMutation.isPending}>
                <PlusIcon size={15} />
                <span>{createMutation.isPending ? t("models.submitting") : t("models.submit")}</span>
              </button>
            </div>
          </form>

          <div className="surface-card stack">
            {modelsQuery.isPending ? (
              <div className="skeleton skeleton-line" style={{ width: "60%" }} />
            ) : (modelsQuery.data?.length ?? 0) === 0 ? (
              <p className="page-subtitle">{t("models.empty")}</p>
            ) : (
              <ul className="studio-list">
                {(modelsQuery.data ?? []).map((model) => (
                  <li key={model.id} className="studio-list-item">
                    <div className="studio-item-meta">
                      <span className="studio-item-title">{model.name}</span>
                      <span className="studio-item-sub">
                        {model.provider_type} · {model.model_identifier}
                        {model.endpoint_url ? ` · ${model.endpoint_url}` : ""}
                      </span>
                    </div>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      disabled={deleteMutation.isPending}
                      onClick={() => deleteMutation.mutate(model.id)}
                    >
                      {t("models.delete")}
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

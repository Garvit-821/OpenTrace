import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, vi } from "vitest";
import { AppRoutes, createQueryClient } from "./App";
import type { ProjectOut, SessionOut } from "./api/client";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const session: SessionOut = {
  user: { id: "019a0000-0000-7000-8000-000000000001", email: "owner@example.com", display_name: "Owner" },
  workspace: { id: "019a0000-0000-7000-8000-000000000002", name: "Local Lab", slug: "local-lab" },
  role: "owner",
  scopes: ["read", "write", "ingest", "admin"],
  api_key_id: null,
};

const project: ProjectOut = {
  id: "019a0000-0000-7000-8000-000000000010",
  workspace_id: "019a0000-0000-7000-8000-000000000002",
  name: "Qwen Lab",
  slug: "qwen-lab",
  description: "Local evaluations",
  content_capture_enabled: false,
  content_capture_violation: "drop",
  remote_judges_allowed: false,
  min_slice_sample_count: 30,
  observation_retention_days: null,
  content_retention_days: null,
  evaluation_output_retention_days: null,
  created_at: "2026-12-30T00:00:00Z",
  updated_at: "2026-12-30T00:00:00Z",
};

function renderAt(path: string) {
  const qc = createQueryClient();
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.restoreAllMocks();
});

test("models page discovers Ollama models and renders registered entries", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    if (url.endsWith("/api/v1/setup/status"))
      return jsonResponse(200, { setup_required: false, setup_enabled: false });
    if (url.endsWith("/api/v1/auth/me")) return jsonResponse(200, session);
    if (url.includes("/api/v1/projects?")) return jsonResponse(200, { items: [project], next_cursor: null });
    if (url.endsWith(`/api/v1/projects/${project.id}/studio/models`)) {
      return jsonResponse(200, [
        {
          id: "m1",
          project_id: project.id,
          name: "Qwen 2.5",
          provider_type: "ollama",
          model_identifier: "qwen2.5:7b",
          endpoint_url: "http://127.0.0.1:11434",
          description: null,
          parameters: {},
          created_at: "2026-12-30T00:00:00Z",
        },
      ]);
    }
    if (url.includes("/api/v1/ollama/models")) {
      return jsonResponse(200, {
        endpoint_url: "http://127.0.0.1:11434",
        available: true,
        detail: "Found 1 local Ollama model(s).",
        models: [
          {
            name: "qwen3:8b",
            size_bytes: 5000,
            modified_at: null,
            digest: "sha256:aaa",
            family: "qwen3",
            parameter_size: "8B",
            quantization_level: "Q4_K_M",
          },
        ],
      });
    }
    return jsonResponse(404, { error: { code: "not_found", message: "missing" } });
  });

  renderAt("/models");
  expect(await screen.findByText("Qwen 2.5")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Discover Ollama" }));
  expect(await screen.findByText("qwen3:8b")).toBeInTheDocument();
});

test("compare page shows regression badge and metric deltas", async () => {
  const runBase = {
    id: "r1",
    project_id: project.id,
    name: "Baseline",
    dataset_id: "d1",
    dataset_name: "Bench",
    model_id: "m1",
    provider_type: "fake",
    model_identifier: "fake-a",
    evaluators: [{ name: "json_valid", config: {} }],
    status: "completed",
    summary: { total_cases: 1, passed_cases: 1, pass_rate: 1.0, avg_latency_ms: 4 },
    error_message: null,
    created_at: "2026-12-30T00:00:00Z",
    finished_at: "2026-12-30T00:00:01Z",
  };
  const runCand = { ...runBase, id: "r2", name: "Candidate", model_identifier: "fake-b" };

  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    if (url.endsWith("/api/v1/setup/status"))
      return jsonResponse(200, { setup_required: false, setup_enabled: false });
    if (url.endsWith("/api/v1/auth/me")) return jsonResponse(200, session);
    if (url.includes("/api/v1/projects?")) return jsonResponse(200, { items: [project], next_cursor: null });
    if (url.endsWith(`/api/v1/projects/${project.id}/runs`)) return jsonResponse(200, [runCand, runBase]);
    if (url.includes(`/api/v1/projects/${project.id}/comparisons`)) {
      return jsonResponse(200, {
        baseline_run: runBase,
        candidate_run: runCand,
        has_regression: true,
        metric_deltas: [
          {
            metric_key: "json_valid",
            baseline_pass_rate: 1.0,
            candidate_pass_rate: 0.0,
            delta_pass_rate: -1.0,
            baseline_mean_score: 1.0,
            candidate_mean_score: 0.0,
            delta_mean_score: -1.0,
            status: "regressed",
          },
        ],
        case_diffs: [
          {
            case_id: "c1",
            prompt: "Return JSON",
            baseline_output: '{"ok":true}',
            candidate_output: "refused",
            baseline_passed: true,
            candidate_passed: false,
            baseline_latency_ms: 4,
            candidate_latency_ms: 6,
            change: "regressed",
          },
        ],
      });
    }
    return jsonResponse(404, { error: { code: "not_found", message: "missing" } });
  });

  renderAt("/compare");
  await waitFor(() => expect(screen.getByRole("button", { name: "Compare" })).not.toBeDisabled());
  fireEvent.click(screen.getByRole("button", { name: "Compare" }));
  expect(await screen.findByText("Regression detected")).toBeInTheDocument();
  expect(screen.getByText("-100%")).toBeInTheDocument();
});

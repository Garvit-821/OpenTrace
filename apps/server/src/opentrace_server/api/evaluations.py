"""Evaluation studio endpoints: Ollama discovery, models, datasets, runs, and comparisons."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, cast

import httpx
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from opentrace_adapters import FakeAdapter, OllamaAdapter, OpenAICompatibleAdapter
from opentrace_adapters.ollama import DEFAULT_OLLAMA_BASE_URL, is_local_endpoint
from opentrace_core.domain import CanonicalCase, ChatMessage, GenerationRequest, ModelConfig, dataset_content_hash
from opentrace_core.protocols import ModelAdapter
from opentrace_evaluators import get_evaluator, list_evaluators
from opentrace_server.api.auth import NO_NUL
from opentrace_server.api.deps import Db, Principal, check_project_access, require_scope
from opentrace_server.db.models import EvalDataset, EvalModel, EvalRun, Project
from opentrace_server.errors import ApiError

router = APIRouter(tags=["evaluations"])
Reader = Annotated[Principal, Depends(require_scope("read"))]
Writer = Annotated[Principal, Depends(require_scope("write"))]

ProviderLiteral = Literal["fake", "ollama", "openai_compatible"]
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slugify(raw: str) -> str:
    slug = _SLUG_RE.sub("-", raw.lower()).strip("-")[:64]
    return slug or "dataset"


def _require_project(db: Session, actor: Principal, project_id: uuid.UUID) -> Project:
    check_project_access(actor, project_id)
    project = db.scalar(
        select(Project).where(
            Project.id == project_id,
            Project.workspace_id == actor.workspace_id,
            Project.deleted_at.is_(None),
        )
    )
    if project is None:
        raise ApiError(404, "not_found", "project not found")
    return project


def _make_adapter(provider_type: str) -> ModelAdapter:
    if provider_type == "fake":
        return FakeAdapter()
    if provider_type == "ollama":
        return OllamaAdapter()
    if provider_type == "openai_compatible":
        return OpenAICompatibleAdapter()
    raise ApiError(400, "invalid_provider", f"Unsupported provider_type {provider_type!r}.")


class OllamaModelInfo(BaseModel):
    name: str
    size_bytes: int | None = None
    modified_at: str | None = None
    digest: str | None = None
    family: str | None = None
    parameter_size: str | None = None
    quantization_level: str | None = None


class OllamaDiscoveryOut(BaseModel):
    endpoint_url: str
    available: bool
    detail: str
    models: list[OllamaModelInfo]


class EvaluatorMetricOut(BaseModel):
    key: str
    label: str
    value_type: str


class EvaluatorOut(BaseModel):
    name: str
    version: str
    family: str
    metrics: list[EvaluatorMetricOut]


class EvalModelCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120, pattern=NO_NUL)
    provider_type: ProviderLiteral
    model_identifier: str = Field(min_length=1, max_length=256, pattern=NO_NUL)
    endpoint_url: str | None = Field(default=None, max_length=512, pattern=NO_NUL)
    description: str | None = Field(default=None, max_length=1000, pattern=NO_NUL)
    parameters: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name", "model_identifier")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("value must not be blank")
        return stripped


class EvalModelOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    provider_type: ProviderLiteral
    model_identifier: str
    endpoint_url: str | None
    description: str | None
    parameters: dict[str, Any]
    created_at: datetime


class EvalDatasetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120, pattern=NO_NUL)
    slug: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    description: str | None = Field(default=None, max_length=2000, pattern=NO_NUL)
    cases: list[dict[str, Any]] = Field(min_length=1, max_length=500)

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("name must not be blank")
        return stripped


class EvalDatasetOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    slug: str
    description: str | None
    case_count: int
    content_hash: str
    created_at: datetime


class EvalDatasetDetailOut(EvalDatasetOut):
    cases: list[dict[str, Any]]


class RunEvaluatorSpec(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    config: dict[str, Any] = Field(default_factory=dict)


class EvalRunCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160, pattern=NO_NUL)
    dataset_id: uuid.UUID
    model_id: uuid.UUID
    evaluators: list[RunEvaluatorSpec] = Field(min_length=1, max_length=12)

    @field_validator("name")
    @classmethod
    def _run_name_not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("name must not be blank")
        return stripped


class EvalRunSummaryOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    dataset_id: uuid.UUID | None
    dataset_name: str
    model_id: uuid.UUID | None
    provider_type: str
    model_identifier: str
    evaluators: list[dict[str, Any]]
    status: str
    summary: dict[str, Any]
    error_message: str | None
    created_at: datetime
    finished_at: datetime | None


class EvalRunDetailOut(EvalRunSummaryOut):
    results: list[dict[str, Any]]


class ComparisonMetricDelta(BaseModel):
    metric_key: str
    baseline_pass_rate: float | None
    candidate_pass_rate: float | None
    delta_pass_rate: float | None
    baseline_mean_score: float | None
    candidate_mean_score: float | None
    delta_mean_score: float | None
    status: Literal["improved", "regressed", "unchanged", "missing"]


class ComparisonCaseDiff(BaseModel):
    case_id: str
    prompt: str
    baseline_output: str | None
    candidate_output: str | None
    baseline_passed: bool
    candidate_passed: bool
    baseline_latency_ms: float | None
    candidate_latency_ms: float | None
    change: Literal["improved", "regressed", "unchanged", "missing"]


class ComparisonOut(BaseModel):
    baseline_run: EvalRunSummaryOut
    candidate_run: EvalRunSummaryOut
    has_regression: bool
    metric_deltas: list[ComparisonMetricDelta]
    case_diffs: list[ComparisonCaseDiff]


def _model_out(row: EvalModel) -> EvalModelOut:
    return EvalModelOut(
        id=row.id,
        project_id=row.project_id,
        name=row.name,
        provider_type=cast(ProviderLiteral, row.provider_type),
        model_identifier=row.model_identifier,
        endpoint_url=row.endpoint_url,
        description=row.description,
        parameters=row.parameters_json,
        created_at=row.created_at,
    )


def _dataset_out(row: EvalDataset) -> EvalDatasetOut:
    return EvalDatasetOut(
        id=row.id,
        project_id=row.project_id,
        name=row.name,
        slug=row.slug,
        description=row.description,
        case_count=row.case_count,
        content_hash=row.content_hash,
        created_at=row.created_at,
    )


def _run_summary_out(row: EvalRun) -> EvalRunSummaryOut:
    return EvalRunSummaryOut(
        id=row.id,
        project_id=row.project_id,
        name=row.name,
        dataset_id=row.dataset_id,
        dataset_name=row.dataset_name,
        model_id=row.model_id,
        provider_type=row.provider_type,
        model_identifier=row.model_identifier,
        evaluators=row.evaluators_json,
        status=row.status,
        summary=row.summary_json,
        error_message=row.error_message,
        created_at=row.created_at,
        finished_at=row.finished_at,
    )


def _normalize_case(raw: dict[str, Any], index: int) -> CanonicalCase:
    """Accept canonical OpenTrace cases or compact `{case_id, prompt, reference_output}` records."""
    if "input" in raw and isinstance(raw["input"], dict):
        try:
            return CanonicalCase.model_validate(raw)
        except Exception as exc:
            raise ApiError(422, "invalid_case", f"Case {index + 1} is invalid: {type(exc).__name__}") from None
    prompt = raw.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ApiError(422, "invalid_case", f"Case {index + 1} requires `input.messages` or a non-empty `prompt`.")
    messages: list[ChatMessage] = []
    system_prompt = raw.get("system")
    if isinstance(system_prompt, str) and system_prompt.strip():
        messages.append(ChatMessage(role="system", content=system_prompt))
    messages.append(ChatMessage(role="user", content=prompt))
    case_id = str(raw.get("case_id") or f"case-{index + 1}")
    payload: dict[str, Any] = {
        "case_id": case_id,
        "input": {"messages": [m.model_dump() for m in messages]},
        "expected_behavior": raw.get("expected_behavior") or "should_answer",
        "language": raw.get("language") or "en",
        "category": raw.get("category") or "general",
    }
    if "reference_output" in raw and raw["reference_output"] is not None:
        payload["reference_output"] = raw["reference_output"]
    if isinstance(raw.get("output_schema"), dict):
        payload["input"]["output_schema"] = raw["output_schema"]
    if isinstance(raw.get("evaluator_config"), dict):
        payload["evaluator_config"] = raw["evaluator_config"]
    try:
        return CanonicalCase.model_validate(payload)
    except Exception as exc:
        raise ApiError(422, "invalid_case", f"Case {index + 1} is invalid: {type(exc).__name__}") from None


@router.get("/evaluators", response_model=list[EvaluatorOut])
def get_evaluators(_actor: Reader) -> list[EvaluatorOut]:
    out: list[EvaluatorOut] = []
    for info in list_evaluators():
        out.append(
            EvaluatorOut(
                name=info.name,
                version=info.version,
                family=info.family,
                metrics=[
                    EvaluatorMetricOut(
                        key=m.key,
                        label=m.name,
                        value_type=m.scale.kind,
                    )
                    for m in info.metric_definitions
                ],
            )
        )
    return out


@router.get("/ollama/models", response_model=OllamaDiscoveryOut)
def discover_ollama_models(
    _actor: Reader,
    endpoint_url: Annotated[str, Query(max_length=256)] = DEFAULT_OLLAMA_BASE_URL,
) -> OllamaDiscoveryOut:
    cleaned = endpoint_url.strip().rstrip("/") or DEFAULT_OLLAMA_BASE_URL
    if not is_local_endpoint(cleaned):
        raise ApiError(400, "egress_denied", "Ollama discovery only allows local loopback endpoints.")
    adapter = OllamaAdapter()
    try:
        items = adapter.list_models(endpoint_url=cleaned, timeout_seconds=3.0)
    except httpx.HTTPError as exc:
        return OllamaDiscoveryOut(
            endpoint_url=cleaned,
            available=False,
            detail=f"Ollama is unreachable ({type(exc).__name__}). Start Ollama with `ollama serve`.",
            models=[],
        )
    except ValueError:
        return OllamaDiscoveryOut(
            endpoint_url=cleaned,
            available=False,
            detail="Ollama returned an unexpected response from /api/tags.",
            models=[],
        )
    return OllamaDiscoveryOut(
        endpoint_url=cleaned,
        available=True,
        detail=f"Found {len(items)} local Ollama model(s).",
        models=[OllamaModelInfo(**item) for item in items],
    )


@router.get("/projects/{project_id}/studio/models", response_model=list[EvalModelOut])
def list_studio_models(project_id: uuid.UUID, db: Db, actor: Reader) -> list[EvalModelOut]:
    _require_project(db, actor, project_id)
    rows = db.scalars(
        select(EvalModel)
        .where(EvalModel.project_id == project_id, EvalModel.workspace_id == actor.workspace_id)
        .order_by(EvalModel.created_at.desc())
    ).all()
    return [_model_out(r) for r in rows]


@router.post("/projects/{project_id}/studio/models", response_model=EvalModelOut, status_code=201)
def create_studio_model(project_id: uuid.UUID, body: EvalModelCreate, db: Db, actor: Writer) -> EvalModelOut:
    _require_project(db, actor, project_id)
    adapter = _make_adapter(body.provider_type)
    endpoint = body.endpoint_url
    if body.provider_type == "ollama" and not endpoint:
        endpoint = DEFAULT_OLLAMA_BASE_URL
    cfg = ModelConfig(
        provider_type=body.provider_type,
        model_identifier=body.model_identifier,
        endpoint_url=endpoint,
        endpoint_scope="local",
        extra_params=body.parameters,
    )
    validation = adapter.validate_config(cfg)
    if not validation.ok:
        raise ApiError(422, "invalid_model_config", validation.issues[0].message)
    row = EvalModel(
        workspace_id=actor.workspace_id,
        project_id=project_id,
        name=body.name,
        provider_type=body.provider_type,
        model_identifier=body.model_identifier,
        endpoint_url=endpoint,
        description=body.description,
        parameters_json=body.parameters,
    )
    db.add(row)
    db.flush()
    return _model_out(row)


@router.delete("/projects/{project_id}/studio/models/{model_id}", status_code=204)
def delete_studio_model(project_id: uuid.UUID, model_id: uuid.UUID, db: Db, actor: Writer) -> None:
    _require_project(db, actor, project_id)
    row = db.scalar(
        select(EvalModel).where(
            EvalModel.id == model_id,
            EvalModel.project_id == project_id,
            EvalModel.workspace_id == actor.workspace_id,
        )
    )
    if row is None:
        raise ApiError(404, "not_found", "model not found")
    db.delete(row)


@router.get("/projects/{project_id}/studio/datasets", response_model=list[EvalDatasetOut])
def list_studio_datasets(project_id: uuid.UUID, db: Db, actor: Reader) -> list[EvalDatasetOut]:
    _require_project(db, actor, project_id)
    rows = db.scalars(
        select(EvalDataset)
        .where(EvalDataset.project_id == project_id, EvalDataset.workspace_id == actor.workspace_id)
        .order_by(EvalDataset.created_at.desc())
    ).all()
    return [_dataset_out(r) for r in rows]


@router.get("/projects/{project_id}/studio/datasets/{dataset_id}", response_model=EvalDatasetDetailOut)
def get_studio_dataset(project_id: uuid.UUID, dataset_id: uuid.UUID, db: Db, actor: Reader) -> EvalDatasetDetailOut:
    _require_project(db, actor, project_id)
    row = db.scalar(
        select(EvalDataset).where(
            EvalDataset.id == dataset_id,
            EvalDataset.project_id == project_id,
            EvalDataset.workspace_id == actor.workspace_id,
        )
    )
    if row is None:
        raise ApiError(404, "not_found", "dataset not found")
    return EvalDatasetDetailOut(**_dataset_out(row).model_dump(), cases=row.cases_json)


@router.post("/projects/{project_id}/studio/datasets", response_model=EvalDatasetDetailOut, status_code=201)
def create_studio_dataset(
    project_id: uuid.UUID, body: EvalDatasetCreate, db: Db, actor: Writer
) -> EvalDatasetDetailOut:
    _require_project(db, actor, project_id)
    canonical_cases = [_normalize_case(raw, idx) for idx, raw in enumerate(body.cases)]
    serialized = [c.model_dump(mode="json") for c in canonical_cases]
    digest = dataset_content_hash(canonical_cases)
    slug = body.slug or _slugify(body.name)
    row = EvalDataset(
        workspace_id=actor.workspace_id,
        project_id=project_id,
        name=body.name,
        slug=slug,
        description=body.description,
        cases_json=serialized,
        case_count=len(serialized),
        content_hash=digest,
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ApiError(409, "slug_taken", f"A dataset with slug {slug!r} already exists in this project.") from None
    return EvalDatasetDetailOut(**_dataset_out(row).model_dump(), cases=row.cases_json)


@router.delete("/projects/{project_id}/studio/datasets/{dataset_id}", status_code=204)
def delete_studio_dataset(project_id: uuid.UUID, dataset_id: uuid.UUID, db: Db, actor: Writer) -> None:
    _require_project(db, actor, project_id)
    row = db.scalar(
        select(EvalDataset).where(
            EvalDataset.id == dataset_id,
            EvalDataset.project_id == project_id,
            EvalDataset.workspace_id == actor.workspace_id,
        )
    )
    if row is None:
        raise ApiError(404, "not_found", "dataset not found")
    db.delete(row)


def _summarize_results(results: list[dict[str, Any]]) -> dict[str, Any]:
    total_cases = len(results)
    passed_cases = sum(1 for r in results if r.get("passed") is True)
    failed_generations = sum(1 for r in results if r.get("generation_status") == "failed")
    latencies = [float(r["latency_ms"]) for r in results if isinstance(r.get("latency_ms"), (int, float))]
    metric_buckets: dict[str, list[dict[str, Any]]] = {}
    for row in results:
        for ev in row.get("evaluations", []):
            key = str(ev.get("metric_key") or "unknown")
            metric_buckets.setdefault(key, []).append(ev)

    metrics_summary: dict[str, dict[str, Any]] = {}
    for key, items in sorted(metric_buckets.items()):
        scores = [float(m["score_numeric"]) for m in items if isinstance(m.get("score_numeric"), (int, float))]
        passes = sum(1 for m in items if m.get("score_numeric") == 1.0 or m.get("score_label") == "pass")
        metrics_summary[key] = {
            "count": len(items),
            "pass_count": passes,
            "pass_rate": round(passes / len(items), 4) if items else None,
            "mean_score": round(sum(scores) / len(scores), 4) if scores else None,
        }

    return {
        "total_cases": total_cases,
        "passed_cases": passed_cases,
        "pass_rate": round(passed_cases / total_cases, 4) if total_cases else 0.0,
        "failed_generations": failed_generations,
        "avg_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else None,
        "metrics": metrics_summary,
    }


@router.get("/projects/{project_id}/runs", response_model=list[EvalRunSummaryOut])
def list_runs(project_id: uuid.UUID, db: Db, actor: Reader) -> list[EvalRunSummaryOut]:
    _require_project(db, actor, project_id)
    rows = db.scalars(
        select(EvalRun)
        .where(EvalRun.project_id == project_id, EvalRun.workspace_id == actor.workspace_id)
        .order_by(EvalRun.created_at.desc())
    ).all()
    return [_run_summary_out(r) for r in rows]


@router.get("/projects/{project_id}/runs/{run_id}", response_model=EvalRunDetailOut)
def get_run(project_id: uuid.UUID, run_id: uuid.UUID, db: Db, actor: Reader) -> EvalRunDetailOut:
    _require_project(db, actor, project_id)
    row = db.scalar(
        select(EvalRun).where(
            EvalRun.id == run_id,
            EvalRun.project_id == project_id,
            EvalRun.workspace_id == actor.workspace_id,
        )
    )
    if row is None:
        raise ApiError(404, "not_found", "run not found")
    return EvalRunDetailOut(**_run_summary_out(row).model_dump(), results=row.results_json)


@router.post("/projects/{project_id}/runs", response_model=EvalRunDetailOut, status_code=201)
def create_run(project_id: uuid.UUID, body: EvalRunCreate, db: Db, actor: Writer) -> EvalRunDetailOut:
    _require_project(db, actor, project_id)
    dataset = db.scalar(
        select(EvalDataset).where(
            EvalDataset.id == body.dataset_id,
            EvalDataset.project_id == project_id,
            EvalDataset.workspace_id == actor.workspace_id,
        )
    )
    if dataset is None:
        raise ApiError(404, "not_found", "dataset not found")
    model = db.scalar(
        select(EvalModel).where(
            EvalModel.id == body.model_id,
            EvalModel.project_id == project_id,
            EvalModel.workspace_id == actor.workspace_id,
        )
    )
    if model is None:
        raise ApiError(404, "not_found", "model not found")

    adapter = _make_adapter(model.provider_type)
    evaluators_loaded = []
    for spec in body.evaluators:
        try:
            ev = get_evaluator(spec.name)
        except Exception:
            raise ApiError(422, "evaluator_not_found", f"Unknown evaluator {spec.name!r}.") from None
        check = ev.validate_config(spec.config)
        if not check.ok:
            raise ApiError(422, "invalid_evaluator_config", check.issues[0].message)
        evaluators_loaded.append((ev, spec.config))

    model_cfg = ModelConfig(
        provider_type=cast(Literal["fake", "ollama", "openai_compatible", "transformers"], model.provider_type),
        model_identifier=model.model_identifier,
        endpoint_url=model.endpoint_url,
        endpoint_scope="local",
        extra_params=model.parameters_json,
    )

    case_results: list[dict[str, Any]] = []
    for raw_case in dataset.cases_json:
        case = CanonicalCase.model_validate(raw_case)
        user_prompt = next((m.content for m in reversed(case.input.messages) if m.role == "user"), "")
        req = GenerationRequest(
            case_id=case.case_id,
            messages=case.input.messages,
            response_schema=case.input.output_schema,
        )
        gen = adapter.generate(req, model_cfg)
        eval_items: list[dict[str, Any]] = []
        all_passed = gen.status == "succeeded"
        for ev, base_cfg in evaluators_loaded:
            merged_cfg = dict(base_cfg)
            scored = ev.evaluate(case, gen, merged_cfg)
            for item in scored:
                item_pass = item.score_numeric == 1.0 or item.score_label == "pass"
                if not item_pass:
                    all_passed = False
                eval_items.append(
                    {
                        "evaluator": ev.name,
                        "metric_key": item.metric_key,
                        "status": item.status,
                        "score_numeric": item.score_numeric,
                        "score_label": item.score_label,
                        "explanation": item.explanation,
                    }
                )
        case_results.append(
            {
                "case_id": case.case_id,
                "prompt": user_prompt,
                "generation_status": gen.status,
                "output_text": gen.output_text,
                "finish_reason": gen.finish_reason,
                "error_type": gen.error_type,
                "error_message": gen.error_message_redacted,
                "latency_ms": round(gen.latency_ms, 2) if gen.latency_ms is not None else None,
                "input_tokens": gen.usage.input_tokens,
                "output_tokens": gen.usage.output_tokens,
                "passed": all_passed,
                "evaluations": eval_items,
            }
        )

    summary = _summarize_results(case_results)
    now = datetime.now(UTC)
    run = EvalRun(
        workspace_id=actor.workspace_id,
        project_id=project_id,
        name=body.name,
        dataset_id=dataset.id,
        dataset_name=dataset.name,
        model_id=model.id,
        provider_type=model.provider_type,
        model_identifier=model.model_identifier,
        evaluators_json=[s.model_dump() for s in body.evaluators],
        status="completed",
        summary_json=summary,
        results_json=case_results,
        error_message=None,
        finished_at=now,
    )
    db.add(run)
    db.flush()
    return EvalRunDetailOut(**_run_summary_out(run).model_dump(), results=run.results_json)


@router.get("/projects/{project_id}/comparisons", response_model=ComparisonOut)
def compare_runs(
    project_id: uuid.UUID,
    baseline_run_id: uuid.UUID,
    candidate_run_id: uuid.UUID,
    db: Db,
    actor: Reader,
) -> ComparisonOut:
    _require_project(db, actor, project_id)
    base = db.scalar(
        select(EvalRun).where(
            EvalRun.id == baseline_run_id,
            EvalRun.project_id == project_id,
            EvalRun.workspace_id == actor.workspace_id,
        )
    )
    cand = db.scalar(
        select(EvalRun).where(
            EvalRun.id == candidate_run_id,
            EvalRun.project_id == project_id,
            EvalRun.workspace_id == actor.workspace_id,
        )
    )
    if base is None or cand is None:
        raise ApiError(404, "not_found", "one or both runs not found")

    base_metrics: dict[str, dict[str, Any]] = base.summary_json.get("metrics", {})
    cand_metrics: dict[str, dict[str, Any]] = cand.summary_json.get("metrics", {})
    all_keys = sorted(set(base_metrics) | set(cand_metrics))
    metric_deltas: list[ComparisonMetricDelta] = []
    has_regression = False
    for key in all_keys:
        bm = base_metrics.get(key)
        cm = cand_metrics.get(key)
        b_rate = bm.get("pass_rate") if bm else None
        c_rate = cm.get("pass_rate") if cm else None
        b_mean = bm.get("mean_score") if bm else None
        c_mean = cm.get("mean_score") if cm else None
        d_rate = round(c_rate - b_rate, 4) if (b_rate is not None and c_rate is not None) else None
        d_mean = round(c_mean - b_mean, 4) if (b_mean is not None and c_mean is not None) else None
        status: Literal["improved", "regressed", "unchanged", "missing"]
        if d_rate is None:
            status = "missing"
        elif d_rate < 0:
            status = "regressed"
            has_regression = True
        elif d_rate > 0:
            status = "improved"
        else:
            status = "unchanged"
        metric_deltas.append(
            ComparisonMetricDelta(
                metric_key=key,
                baseline_pass_rate=b_rate,
                candidate_pass_rate=c_rate,
                delta_pass_rate=d_rate,
                baseline_mean_score=b_mean,
                candidate_mean_score=c_mean,
                delta_mean_score=d_mean,
                status=status,
            )
        )

    base_by_id = {str(r.get("case_id")): r for r in base.results_json}
    cand_by_id = {str(r.get("case_id")): r for r in cand.results_json}
    case_diffs: list[ComparisonCaseDiff] = []
    for cid in sorted(set(base_by_id) | set(cand_by_id)):
        br = base_by_id.get(cid)
        cr = cand_by_id.get(cid)
        b_pass = bool(br.get("passed")) if br else False
        c_pass = bool(cr.get("passed")) if cr else False
        change: Literal["improved", "regressed", "unchanged", "missing"]
        if not br or not cr:
            change = "missing"
        elif b_pass and not c_pass:
            change = "regressed"
            has_regression = True
        elif not b_pass and c_pass:
            change = "improved"
        else:
            change = "unchanged"
        case_diffs.append(
            ComparisonCaseDiff(
                case_id=cid,
                prompt=str((cr or br or {}).get("prompt") or ""),
                baseline_output=br.get("output_text") if br else None,
                candidate_output=cr.get("output_text") if cr else None,
                baseline_passed=b_pass,
                candidate_passed=c_pass,
                baseline_latency_ms=br.get("latency_ms") if br else None,
                candidate_latency_ms=cr.get("latency_ms") if cr else None,
                change=change,
            )
        )

    return ComparisonOut(
        baseline_run=_run_summary_out(base),
        candidate_run=_run_summary_out(cand),
        has_regression=has_regression,
        metric_deltas=metric_deltas,
        case_diffs=case_diffs,
    )

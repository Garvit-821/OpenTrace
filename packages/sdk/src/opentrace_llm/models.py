"""Typed public SDK models."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

ViolationMode = Literal["drop", "reject"]


class Project(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    slug: str
    description: str | None = None
    content_capture_enabled: bool
    content_capture_violation: ViolationMode
    remote_judges_allowed: bool
    min_slice_sample_count: int
    observation_retention_days: int | None = None
    content_retention_days: int | None = None
    evaluation_output_retention_days: int | None = None
    created_at: datetime
    updated_at: datetime

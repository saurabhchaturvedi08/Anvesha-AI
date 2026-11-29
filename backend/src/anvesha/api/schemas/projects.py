import uuid
from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from anvesha.templates import TemplateId

Depth = Literal["quick", "standard", "deep"]


class ProjectCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    title: str = Field(min_length=1, max_length=255)
    objective: str = Field(min_length=1, max_length=10_000)
    depth: Depth = "standard"
    template: TemplateId = Field(
        default="general", description="The kind of research (see GET /api/v1/templates)."
    )


class ProjectUpdate(BaseModel):
    """Partial update: only fields present in the request body are changed."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=255)
    objective: str | None = Field(default=None, min_length=1, max_length=10_000)
    depth: Depth | None = None
    template: TemplateId | None = None

    @model_validator(mode="after")
    def _reject_explicit_nulls(self) -> Self:
        nulls = sorted(name for name in self.model_fields_set if getattr(self, name) is None)
        if nulls:
            raise ValueError(f"Fields cannot be null: {', '.join(nulls)}")
        return self


class ProjectRunBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: Literal["queued", "running", "awaiting_approval", "completed", "failed", "cancelled"]
    created_at: datetime
    finished_at: datetime | None


class ProjectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    objective: str
    depth: Depth
    template: TemplateId
    created_at: datetime
    updated_at: datetime
    latest_run: ProjectRunBrief | None = Field(
        default=None, description="The project's most recent research run."
    )

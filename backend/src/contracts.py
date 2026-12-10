from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=150)
    password: str = Field(min_length=1, max_length=128)


class StartRun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    options: dict[str, JsonValue] = Field(default_factory=dict, max_length=20)


class ReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    decision: Literal["approved", "returned"]
    note: str = Field(min_length=3, max_length=500)


class HandoffIssueInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_ids: list[str] = Field(default_factory=list, max_length=10)
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=120)

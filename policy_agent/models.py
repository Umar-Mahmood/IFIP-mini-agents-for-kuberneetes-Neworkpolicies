"""Pydantic data models shared across all agents."""

from __future__ import annotations
from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field


class PolicyIntent(BaseModel):
    """Natural language intent provided by the user."""
    description: str
    source_namespace: Optional[str] = None
    target_namespace: Optional[str] = None


class CriticError(BaseModel):
    kind: str          # "syntax" | "semantic" | "security"
    message: str


class CriticReport(BaseModel):
    has_errors: bool
    errors: list[CriticError] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0, default=1.0)
    raw_response: str = ""


class ConnectivityTest(BaseModel):
    description: str
    source: str
    destination: str
    port: int
    expected_allowed: bool
    actual_allowed: Optional[bool] = None

    @property
    def passed(self) -> bool:
        return self.actual_allowed == self.expected_allowed


class VerifierReport(BaseModel):
    dry_run_passed: bool
    dry_run_error: str = ""
    runtime_tests: list[ConnectivityTest] = Field(default_factory=list)

    @property
    def all_tests_passed(self) -> bool:
        return self.dry_run_passed and all(t.passed for t in self.runtime_tests)

    @property
    def failed_tests(self) -> list[ConnectivityTest]:
        return [t for t in self.runtime_tests if not t.passed]


class IterationResult(BaseModel):
    iteration: int
    yaml_policy: str
    critic_report: CriticReport
    verifier_report: VerifierReport


class PipelineResult(BaseModel):
    intent: PolicyIntent
    final_yaml: str
    success: bool
    iterations: int
    iteration_history: list[IterationResult] = Field(default_factory=list)
    message: str = ""

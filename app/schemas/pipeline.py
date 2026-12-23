"""Schemas the agents must satisfy. The model's output is validated against these."""

from enum import Enum
from pathlib import PurePosixPath
from typing import Annotated, Dict, List, Literal, Optional

from pydantic import AfterValidator, BaseModel, Field, model_validator


def _safe_path(value: str) -> str:
    """Reject paths that could write outside the repository or into git metadata."""
    path = PurePosixPath(value)
    if (
        not path.parts
        or path.is_absolute()
        or "\\" in value
        or "\0" in value
        or ".." in path.parts
        or ".git" in (p.lower() for p in path.parts)
    ):
        raise ValueError(f"filepath must be a relative path inside the repository: {value!r}")
    return str(path)


RepoPath = Annotated[str, AfterValidator(_safe_path)]


class ActionType(str, Enum):
    ANALYZE_REQUIREMENTS = "analyze_requirements"
    GENERATE_CODE = "generate_code"
    GENERATE_TESTS = "generate_tests"
    FULL_PIPELINE = "full_pipeline"
    REVIEW_PULL_REQUEST = "review_pull_request"


class Requirement(BaseModel):
    id: str = Field(pattern=r"^[A-Z]+-\d+$")
    type: Literal["functional", "non-functional", "constraint"]
    description: str = Field(min_length=10)
    priority: Literal["high", "medium", "low"]
    acceptance_criteria: List[str] = []
    edge_cases: List[str] = []
    ambiguities: List[str] = []


class RequirementSpec(BaseModel):
    context_summary: str
    requirements: List[Requirement] = Field(min_length=1)
    assumptions: List[str] = []

    @model_validator(mode="after")
    def _unique_ids(self):
        ids = [r.id for r in self.requirements]
        if len(ids) != len(set(ids)):
            raise ValueError("requirement ids must be unique")
        return self


class FileEdit(BaseModel):
    search: str = Field(min_length=1)
    replace: str


class CodeChange(BaseModel):
    filepath: RepoPath
    action: Literal["edited", "create", "modify", "delete"] = Field(
        description="edited: already changed with the editing tools"
    )
    content: Optional[str] = None
    edits: List[FileEdit] = []
    purpose: str
    implements_requirements: List[str] = Field(min_length=1)

    @model_validator(mode="after")
    def _payload_matches_action(self):
        if self.action == "create" and self.content is None:
            raise ValueError(f"{self.filepath}: 'create' needs 'content'")
        if self.action == "modify" and not self.edits:
            raise ValueError(f"{self.filepath}: 'modify' needs 'edits'")
        return self


class CodeOutput(BaseModel):
    changes: List[CodeChange] = Field(min_length=1)
    integration_steps: List[str] = []
    dependencies_required: List[str] = []
    patterns_followed: List[str] = []
    assumptions: List[str] = []


class TestFile(BaseModel):
    __test__ = False
    filepath: RepoPath
    content: Optional[str] = Field(None, min_length=1, description="Leave out when written with the tools")


class TestCase(BaseModel):
    __test__ = False
    name: str
    description: str
    test_type: Literal["unit", "integration", "e2e"] = "unit"
    target_file: str = ""
    covers_requirements: List[str] = Field(min_length=1)


class TestOutput(BaseModel):
    __test__ = False
    testing_framework: str
    framework_evidence: str
    files: List[TestFile] = Field(min_length=1)
    tests: List[TestCase] = Field(min_length=1)
    setup_instructions: List[str] = []
    assumptions: List[str] = []


class RepairOutput(BaseModel):
    diagnosis: str
    files: List[TestFile] = Field(min_length=1)


class RevisionOutput(BaseModel):
    reply: str = Field(min_length=1, description="Answer to the user: what you changed and why, or the answer")
    files: List[TestFile] = Field([], description="Every file you changed. Empty if nothing had to change")
    tests: List[TestCase] = Field([], description="Only when test functions changed: the complete new list")
    requirements: List[Requirement] = Field(
        [], description="Only when the user changed what is required: the complete new list"
    )


Severity = Literal["critical", "high", "medium", "low"]


class Finding(BaseModel):
    id: str = Field(pattern=r"^F\d+$", description="F1, F2, ...")
    title: str = Field(min_length=5, max_length=200)
    severity: Severity
    category: Literal["bug", "security", "regression", "missing_requirement", "performance", "tests", "maintainability"]
    path: RepoPath
    line: Optional[int] = Field(None, ge=1, description="Line in the file as it is after the change")
    explanation: str = Field(description="What is wrong and why")
    failure: str = Field(description="Concrete input or situation, and the wrong result")
    evidence: Literal["reproduced", "traced"] = Field(
        description="reproduced: a test or check you ran shows it. traced: you followed the code that leads to it"
    )
    suggestion: str = Field("", description="How to fix it")


class ReviewOutput(BaseModel):
    summary: str = Field(description="What the pull request does and whether it achieves it, in 2 to 4 sentences")
    findings: List[Finding] = []

    @model_validator(mode="after")
    def _unique(self):
        if len({f.id for f in self.findings}) != len(self.findings):
            raise ValueError("finding ids must be unique")
        return self


class Judgement(BaseModel):
    id: str
    holds: bool
    severity: Severity
    reason: str


class CheckedFindings(BaseModel):
    judgements: List[Judgement]


class Review(BaseModel):
    verdict: Literal["clean", "comments", "changes_requested"]
    summary: str
    findings: List[Finding]
    dismissed: List[Dict[str, str]] = []


class ResolvedFile(BaseModel):
    """A change after it was applied to the real file, with a computed diff."""

    filepath: str
    action: Literal["create", "modify", "delete"]
    kind: Literal["code", "test"]
    original: Optional[str] = None
    content: Optional[str] = None
    mode: str = "100644"
    diff: str = ""
    additions: int = 0
    deletions: int = 0
    purpose: str = ""
    implements_requirements: List[str] = []


class Check(BaseModel):
    name: str
    status: Literal["passed", "failed", "skipped"]
    summary: str
    output: str = ""


class Verification(BaseModel):
    """`verified` is only ever reached when every check ran and passed."""

    verdict: Literal["verified", "unverified", "failed"]
    checks: List[Check]
    impact: Dict[str, List[str]] = {}

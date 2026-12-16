from typing import Literal, TypedDict

from pydantic import BaseModel, Field

ISSUE_TYPES = Literal[
    "null_pointer",
    "key_error",
    "off_by_one",
    "index_out_of_bounds",
    "division_by_zero",
    "resource_leak",
    "exception_swallowing",
    "race_condition",
    "sql_injection",
    "logic_error",
    "design_issue",
]

SEVERITY = Literal["high", "medium", "low"]


class Issue(BaseModel):
    line: int = Field(description="问题所在行号，从 1 开始")
    type: ISSUE_TYPES = Field(description="缺陷类型")
    severity: SEVERITY = Field(description="严重程度")
    description: str = Field(description="问题是什么，为什么是问题")
    suggestion: str = Field(description="建议怎么改，不要直接给完整代码")
    evidence: str = Field(default="", description="支撑该判断的工具输出或代码片段")


class ReviewOutput(BaseModel):
    issues: list[Issue] = Field(description="发现的问题清单，没有问题则为空列表")


class Decision(BaseModel):
    index: int = Field(description="对应 issues 列表中的序号，从 0 开始")
    verdict: Literal["confirmed", "rejected"] = Field(description="确认或否决")
    reason: str = Field(description="判断依据")


class VerifyOutput(BaseModel):
    decisions: list[Decision] = Field(description="对每条问题的裁决")


class ReviewReport(BaseModel):
    summary: str = Field(description="一句话概括审查结论")
    issues: list[Issue] = Field(description="确认后的问题，按严重程度排序")
    notes: str = Field(default="", description="补充说明，如工具已覆盖的问题")


class JudgeOutput(BaseModel):
    missed_lines: list[int] = Field(description="人工标注的缺陷中，报告未覆盖的行号")
    unsupported_lines: list[int] = Field(
        description="报告中没有代码依据、或把正确实现报成缺陷的行号"
    )
    not_actionable_lines: list[int] = Field(description="报告中建议无法照着改的行号")
    reason: str = Field(description="判断依据")


class ReviewState(TypedDict):
    file_path: str
    code: str
    project_doc: str
    tool_results: list[str]
    review: ReviewOutput | None
    verify: VerifyOutput | None
    report: ReviewReport | None
    attempts: int
    tool_calls: int

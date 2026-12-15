"""定义 LangGraph 节点共享的报销核对状态。

输入报销单、PDF 路径和查重历史；节点逐步补上抽取、结论与最终报告。
"""

from pathlib import Path
from operator import add
from typing import Annotated, NotRequired, TypedDict

from app.schemas import AuditReport, Claim, Decision, ExtractionResult, Finding, Judgment, ReviewRecord, StepTrace


# ---------- 图状态 ----------


class AuditState(TypedDict):
    """一次报销核对在各节点之间传递的数据。"""

    claim: Claim
    pdf_path: Path
    history: dict[str, str]
    extraction: NotRequired[ExtractionResult]
    crosscheck: NotRequired[dict[str, dict]]
    crosscheck_findings: NotRequired[list[Finding]]
    findings: NotRequired[list[Finding]]
    baseline_decision: NotRequired[Decision]
    judgment: NotRequired[Judgment]
    judge_source: NotRequired[str]
    decision: NotRequired[Decision]
    needs_review: NotRequired[bool]
    review_reason: NotRequired[str | None]
    review: NotRequired[ReviewRecord]
    report: NotRequired[AuditReport]
    trace: Annotated[list[StepTrace], add]

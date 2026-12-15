"""数据结构定义：发票、报销单、标准答案。

生成器、字段抽取、评测都共用这里的定义，保证三者字段一致。
"""

from datetime import date, datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.i18n import t


class Category(str, Enum):
    """报销单上的费用类别。"""

    MEAL = "餐饮"
    HOTEL = "住宿"
    TRANSPORT = "交通"
    OFFICE = "办公用品"


class Decision(str, Enum):
    """核对结论。"""

    APPROVE = "approve"  # 通过
    REJECT = "reject"  # 驳回
    HUMAN_REVIEW = "human_review"  # 转人工复核


class ErrorType(str, Enum):
    """生成数据时注入的错误类型，对应制度条款。"""

    EXPIRED = "expired"  # P01 超期
    DUPLICATE = "duplicate"  # P02 重复报销
    CLAIM_MISMATCH = "claim_mismatch"  # P03 报销金额与发票不一致
    AMOUNT_MISMATCH = "amount_mismatch"  # P04 发票自身金额算不平
    OVER_LIMIT = "over_limit"  # P05–P08 超标准
    NON_REIMBURSABLE = "non_reimbursable"  # P09 不予报销项目
    CATEGORY_MISMATCH = "category_mismatch"  # P10 类别不符（转人工）
    LARGE_AMOUNT = "large_amount"  # P11 大额转人工
    INVOICE_NO_MISMATCH = "invoice_no_mismatch"  # P12 发票号不符转人工


class Invoice(BaseModel):
    """发票上能读到的字段，也是字段抽取的目标结构。"""

    invoice_no: str = Field(description=t("发票号码：全电发票为 20 位；旧版增值税发票为 8 位，不含发票代码", "Invoice number, 20 digits"))
    issue_date: date = Field(description=t("开票日期", "Invoice date"))
    seller: str = Field(description=t("销售方名称", "Supplier name"))
    buyer: str = Field(description=t("购买方名称", "Buyer (bill-to) name"))
    item: str = Field(description=t("项目名称，如 *餐饮服务*餐费", "Line item description, e.g. *Catering services*Meals"))
    pre_tax_amount: float = Field(description=t("不含税金额（元）", "Amount excluding GST"))
    tax_rate: float = Field(description=t("税率，如 0.06", "GST rate as a decimal, e.g. 0.1; 0 if GST-free"))
    tax_amount: float = Field(description=t("税额（元）", "GST amount"))
    total_amount: float = Field(description=t("价税合计（元）", "Total including GST"))


class Claim(BaseModel):
    """报销单：员工在系统里填写的信息，作为 Agent 的另一部分输入。"""

    claim_id: str
    employee: str
    department: str
    submit_date: date
    category: Category
    claim_amount: float = Field(description="报销金额（元）")
    invoice_no: str
    invoice_file: str = Field(description="发票 PDF 的相对路径")
    attendees: int | None = Field(default=None, description="就餐人数，仅餐饮类")
    city: str | None = Field(default=None, description="入住城市，仅住宿类")
    nights: int | None = Field(default=None, description="入住晚数，仅住宿类")


class Finding(BaseModel):
    """一条核对发现，带制度编号、处理方式和给人看的具体数字。

    不复用 ErrorType：它只标记注入方式，不包含规则发现的具体说明。
    """

    policy: str = Field(description="违反的制度条款编号，如 P05")
    decision: Decision = Field(description="该问题对应的处理方式")
    message: str = Field(description="包含具体数字的中文说明")


class ExtractionResult(BaseModel):
    """一次发票字段抽取的结果，区分调用失败和字段校验失败。"""

    invoice: Invoice | None = Field(description="校验通过的发票字段；失败时为空")
    source: Literal["text", "pdf", "image"] = Field(description="从 PDF 文本、原始 PDF 或图片抽取")
    raw_text: str = Field(description="从 PDF 读取到的原始文本；扫描件为空")
    error: str | None = Field(description="抽取失败的原因；成功时为空")
    attempts: int = Field(description="调用模型的次数")
    failure: Literal["call", "validation"] | None = Field(default=None, description="失败类型：模型调用或字段校验；成功时为空")
    status_code: int | None = Field(default=None, description="模型调用失败时的 HTTP 状态码；没有则为空")
    cached: bool = False


class Judgment(BaseModel):
    """LLM 只写理由，必要时建议把通过升级为人工复核。"""

    summary: str = Field(description=t("一两句核对结论说明", "One or two sentences explaining the audit result"))
    reasons: list[str] = Field(description=t("每条发现对应一句理由，并引用制度编号", "One reason per finding, citing the policy ID"))
    escalate: bool = Field(description=t("规则无问题时是否建议升级为人工复核", "Whether to escalate to human review when the rules found no problem"))
    escalate_reason: str | None = Field(description=t("建议升级的具体原因；不升级时为空", "Specific reason for escalating; null if not escalating"))


class ReviewInput(BaseModel):
    """人工复核输入，只允许通过或驳回。"""

    decision: Literal[Decision.APPROVE, Decision.REJECT]
    reviewer: str
    comment: str

    @field_validator("reviewer", "comment")
    @classmethod
    def non_empty_text(cls, value: str) -> str:
        """去掉空白，避免留下没有签名或意见的复核记录。"""
        value = value.strip()
        if not value:
            raise ValueError(t("复核人和意见不能为空", "Reviewer and comment cannot be empty"))
        return value


class ReviewRecord(BaseModel):
    """人工决策的留痕。"""

    reviewer: str
    decision: Decision
    comment: str
    reviewed_at: datetime
    original_decision: Decision


class StepTrace(BaseModel):
    """一个图节点的耗时和模型用量。"""

    step: str
    seconds: float
    llm_calls: int
    input_tokens: int
    output_tokens: int


class RunStats(BaseModel):
    """一张报销单经过的节点统计。"""

    total_seconds: float
    llm_calls: int
    input_tokens: int
    output_tokens: int
    steps: list[StepTrace]


class AuditReport(BaseModel):
    """整张报销单的最终报告，制度引用和结论由代码控制。"""

    claim_id: str = Field(description="报销单编号")
    decision: Decision = Field(description="最终结论")
    baseline_decision: Decision | None = Field(description="纯规则基线结论；抽取失败时为空")
    findings: list[Finding] = Field(description="代码检查发现的问题")
    cited_policies: list[str] = Field(description="由检查发现生成的制度编号")
    policy_texts: dict[str, str] = Field(description="制度编号对应的原文")
    summary: str = Field(description="给人的结论说明")
    reasons: list[str] = Field(description="每条问题的中文理由")
    needs_review: bool = Field(description="是否需要人工复核")
    review_reason: str | None = Field(description="需要人工复核的原因")
    judge_source: Literal["llm", "template"] = Field(description="理由来自模型还是模板")
    extraction: ExtractionResult = Field(description="发票字段抽取结果")
    crosscheck: dict[str, dict] | None = None
    review: ReviewRecord | None = None
    stats: RunStats | None = None


class AuditStatus(BaseModel):
    """接口返回的审核进度和可查看的报告。"""

    audit_id: str
    claim_id: str
    employee: str | None = None
    claim_amount: float | None = None
    status: Literal["pending_review", "done"]
    created_at: datetime
    updated_at: datetime
    report: AuditReport | None = None
    pending: AuditReport | None = None


class Label(BaseModel):
    """标准答案：只用于评测，Agent 运行时不能读取。"""

    claim_id: str
    invoice: Invoice  # 发票的真实字段，用来评测字段抽取
    expected_decision: Decision
    error_types: list[ErrorType]
    violated_policies: list[str] = Field(description="违反的制度条款编号，如 ['P05']")
    variant: str = "easy"

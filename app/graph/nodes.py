"""报销核对图的节点和路由：抽取、检查、说明、决策与报告。

输入 AuditState 和注入的 LLMClient；每个节点只返回自己新增的状态字段。
"""

import json
import logging
import os
from datetime import datetime, timezone
from time import perf_counter
from typing import Literal

from langgraph.types import interrupt

from app.extraction.cache import ExtractionCache
from app.extraction.extract import extract_invoice, failure_message
from app.extraction.crosscheck import crosscheck
from app.graph.state import AuditState
from app.i18n import IS_EN, t
from app.llm import LLMClient
from app.schemas import AuditReport, Decision, Finding, Judgment, ReviewInput, ReviewRecord, RunStats, StepTrace
from app.tools import run_all_checks, suggest_decision
from app.tools.policy_lookup import get_policy
from app.tools.crosscheck_check import check_crosscheck


# ---------- LLM 判断要求 ----------

JUDGE_PROMPT = """请根据报销单、发票字段、代码发现和制度原文，写一两句结论说明及理由，返回 Judgment JSON。
结论已由规则代码决定，你只负责解释，理由必须引用对应条款编号。
reasons 至少写一条；没有检查发现时，简要说明日期、金额、查重、限额和项目检查已通过。
你不能把驳回或人工复核改成通过，也不能在没有驳回发现时判驳回。
只有规则未查出问题、但确有可疑之处时，才能设置 escalate=true，并写明 escalate_reason。
AI 偶尔会答错，因此不能让模型的文字放过不合规的报销单。"""

JUDGE_PROMPT_EN = """Using the claim, the invoice fields, the code findings and the policy text, write a one- or two-sentence summary and the reasons, and return Judgment JSON. Write everything in English.
The decision has already been made by the rule code; you only explain it, and every reason must cite the relevant policy ID.
Write at least one reason; if there are no findings, briefly say the date, amount, duplicate, limit and item checks all passed.
You may not turn a rejection or human review into an approval, and you may not reject when there is no rejection finding.
Only when the rules found nothing but something is genuinely suspicious may you set escalate=true and give escalate_reason.
AI can be wrong, so the model's wording must never let a non-compliant claim through."""

if IS_EN:
    JUDGE_PROMPT = JUDGE_PROMPT_EN


# ---------- 抽取和检查 ----------


def extract_node(state: AuditState, client: LLMClient, prompt_version: str = "v1",
                 cache: ExtractionCache | None = None) -> dict[str, object]:
    """从 PDF 抽取发票字段，并记录抽取结果。"""
    return {"extraction": extract_invoice(state["pdf_path"], client, prompt_version, cache)}


def route_after_extract(state: AuditState) -> Literal["check", "human_review"]:
    """抽取失败时跳过规则检查和 LLM 判断，直接转人工。"""
    return "check" if state["extraction"].invoice is not None else "human_review"


def crosscheck_node(state: AuditState, client: LLMClient, enabled: bool = True) -> dict[str, object]:
    """缓存只复用首次抽取；每次审核重跑交叉核对，避免复用旧的核验结论。"""
    if not enabled or os.getenv("CROSSCHECK", "on").lower() == "off":
        return {"crosscheck_findings": []}
    result = crosscheck(state["extraction"], state["pdf_path"], client)
    # 检查点只保存普通字典，避免自定义 dataclass 反序列化限制。
    return {
        "crosscheck_findings": check_crosscheck(result),
        "crosscheck": {name: vars(field) for name, field in result.fields.items()},
    }


def check_node(state: AuditState) -> dict[str, object]:
    """运行确定性检查，并给出纯规则基线结论。"""
    invoice = state["extraction"].invoice
    assert invoice is not None
    findings = run_all_checks(invoice, state["claim"], state["history"], state["extraction"].raw_text)
    findings += state.get("crosscheck_findings", [])
    return {"findings": findings, "baseline_decision": suggest_decision(findings)}


# ---------- 理由和路由 ----------


def template_reasons(findings: list[Finding]) -> list[str]:
    """模型漏写理由时，按代码发现补全，不让模型影响规则结论。"""
    return [f"{finding.policy}{t('：', ': ')}{finding.message}" for finding in findings] or [
        t("已核对 P01–P14 各项规则，未发现违反制度的情况", "Checked rules P01–P14; no policy violations found")
    ]


def judge_node(state: AuditState, client: LLMClient) -> dict[str, object]:
    """让模型说明规则结论，失败时改用确定性模板。"""
    invoice = state["extraction"].invoice
    assert invoice is not None
    findings = state["findings"]
    policy_ids = list(dict.fromkeys(finding.policy for finding in findings))
    keys = (("claim", "invoice", "findings", "baseline_decision", "policy_text") if IS_EN
            else ("报销单", "发票", "检查发现", "基线结论", "制度原文"))
    context = dict(zip(keys, (
        state["claim"].model_dump(mode="json"),
        invoice.model_dump(mode="json"),
        [finding.model_dump(mode="json") for finding in findings],
        state["baseline_decision"].value,
        {policy_id: get_policy(policy_id) for policy_id in policy_ids},
    )))
    prompt = JUDGE_PROMPT + "\n\n" + json.dumps(context, ensure_ascii=False, indent=2)
    try:
        judgment = Judgment.model_validate_json(client.generate_json(prompt, Judgment))
        if not judgment.reasons:
            judgment = judgment.model_copy(update={"reasons": template_reasons(findings)})
        return {"judgment": judgment, "judge_source": "llm"}
    # SDK 调用和输出校验都可能失败；理由可退回模板，规则结论不受影响。
    except Exception:
        return {
            "judgment": Judgment(
                summary=t("依据制度规则完成核对。", "Checked against the policy rules."),
                reasons=template_reasons(findings),
                escalate=False,
                escalate_reason=None,
            ),
            "judge_source": "template",
        }


def route_after_judge(state: AuditState) -> Literal["auto_decision", "human_review"]:
    """保留规则基线，只允许通过升级为人工复核。"""
    baseline = state["baseline_decision"]
    if baseline == Decision.HUMAN_REVIEW:
        return "human_review"
    # 驳回不能由 LLM 改成通过；没有驳回发现也不能凭 LLM 判驳回。
    if (
        baseline == Decision.APPROVE
        and state["judgment"].escalate
        and state["judgment"].escalate_reason
        and state["judgment"].escalate_reason.strip()
    ):
        return "human_review"
    return "auto_decision"


# ---------- 决策和报告 ----------


def auto_decision_node(state: AuditState) -> dict[str, object]:
    """保持规则给出的通过或驳回结论。"""
    return {"decision": state["baseline_decision"], "needs_review": False, "review_reason": None}


def human_review_node(state: AuditState, pause_for_review: bool = False) -> dict[str, object]:
    """无暂停时保留原结论；暂停时等待真实复核人决定。"""
    if state["extraction"].invoice is None:
        extraction = state["extraction"]
        # 原始故障只留在服务器日志和抽取结果中，报告使用业务文案。
        logging.getLogger(__name__).warning(
            "发票抽取失败 claim_id=%s failure=%s error=%s",
            state["claim"].claim_id, extraction.failure, extraction.error,
        )
        category, _ = failure_message(extraction)
        reason = {
            "busy": t("识别服务繁忙，本单已转人工复核。",
                      "The invoice reader was busy; this claim has been sent to human review."),
            "unavailable": t("识别服务暂不可用，本单已转人工复核。",
                             "Automatic invoice reading is temporarily unavailable; this claim has been sent to human review."),
            "unreadable": t("部分字段无法从发票中读出，本单已转人工复核。",
                            "Some invoice fields could not be read; this claim has been sent to human review."),
        }[category]
        update = {
            "decision": Decision.HUMAN_REVIEW,
            "needs_review": True,
            "review_reason": reason,
            "judgment": Judgment(
                summary=t("发票字段抽取失败，需人工复核。", "Invoice fields could not be extracted; human review needed."),
                reasons=[reason],
                escalate=False,
                escalate_reason=None,
            ),
            "judge_source": "template",
        }
    else:
        if state["baseline_decision"] == Decision.HUMAN_REVIEW:
            reason = t("；", "; ").join(finding.message for finding in state["findings"] if finding.decision == Decision.HUMAN_REVIEW)
        else:
            reason = state["judgment"].escalate_reason
        update = {"decision": Decision.HUMAN_REVIEW, "needs_review": True, "review_reason": reason}
    if not pause_for_review:
        return update
    # 恢复时 LangGraph 从节点开头重跑；interrupt 前只构造草稿，不能有副作用。
    draft = build_report({**state, **update}, Decision.HUMAN_REVIEW)
    answer = ReviewInput.model_validate(interrupt(draft.model_dump(mode="json")))
    review = ReviewRecord(
        reviewer=answer.reviewer,
        decision=answer.decision,
        comment=answer.comment,
        reviewed_at=datetime.now(timezone.utc),
        original_decision=Decision.HUMAN_REVIEW,
    )
    return {**update, "decision": answer.decision, "review": review}


def build_report(state: AuditState, decision: Decision) -> AuditReport:
    """用同一结构构造待复核草稿和最终报告。"""
    findings = state.get("findings", [])
    policy_ids = list(dict.fromkeys(finding.policy for finding in findings))
    judgment = state["judgment"]
    return AuditReport(
        claim_id=state["claim"].claim_id,
        decision=decision,
        baseline_decision=state.get("baseline_decision"),
        findings=findings,
        cited_policies=policy_ids,
        policy_texts={policy_id: get_policy(policy_id) for policy_id in policy_ids},
        summary=judgment.summary,
        reasons=judgment.reasons,
        needs_review=state["needs_review"],
        review_reason=state["review_reason"],
        judge_source=state["judge_source"],
        extraction=state["extraction"],
        crosscheck=state.get("crosscheck"),
        review=state.get("review"),
    )


def report_node(state: AuditState) -> dict[str, object]:
    """从代码发现生成制度引用并组装最终报告。"""
    started = perf_counter()
    report = build_report(state, state["decision"])
    step = StepTrace(step="report", seconds=perf_counter() - started,
                     llm_calls=0, input_tokens=0, output_tokens=0)
    steps = [*state.get("trace", []), step]
    report.stats = RunStats(
        total_seconds=sum(item.seconds for item in steps),
        llm_calls=sum(item.llm_calls for item in steps),
        input_tokens=sum(item.input_tokens for item in steps),
        output_tokens=sum(item.output_tokens for item in steps),
        steps=steps,
    )
    return {"report": report, "trace": [step]}

"""在临时审核库上评测复核助手选工具的表现。"""

import json
import random
import tempfile
from datetime import datetime
from pathlib import Path

from app.assistant import MAX_STEPS, ask_assistant
from app.llm import create_client
from app.schemas import ErrorType, Invoice, Judgment, ReviewInput
from app.service import AuditService
from data.generate import build_sample, new_invoice_no
from eval.rate_limit import RateLimitedClient


QUESTIONS = [
    ("这个员工以前报过哪些单？", "employee_history"),
    ("这个员工以前有没有类似的单？", "employee_history"),
    ("P10 同类情况以前是怎么处理的？", "similar_reviews"),
    ("这张单为什么转人工复核？", "get_report"),
    ("P10 制度原文怎么规定？", "get_policy"),
]


class SeedClient:
    """只给建库用的固定抽取和理由，不参与助手评测。"""

    def __init__(self, invoice: Invoice) -> None:
        self.invoice = invoice

    def generate_json(self, prompt: str, schema: type, pdf_bytes: bytes | None = None) -> str:
        if schema is Invoice:
            return self.invoice.model_dump_json()
        return Judgment(
            summary="类别需要人工核实。", reasons=["P10：类别与发票项目不一致。"],
            escalate=False, escalate_reason=None,
        ).model_dump_json()


def seed_service(db_path: Path, review_comment: str = "项目类别不符，维持驳回。") -> tuple[AuditService, str]:
    """用固定样本造两张已复核历史单和一张当前待复核单。"""
    rng = random.Random(7)
    used: set[str] = set()
    history_nos = [new_invoice_no(rng, used) for _ in range(10)]
    claim, label = build_sample(1, ErrorType.CATEGORY_MISMATCH, rng, used, history_nos)
    service = AuditService(SeedClient(label.invoice), db_path, db_path.parent / "history.json")
    # 建库时使用固定可读文本，不依赖 PDF 或真实模型。
    from app.extraction import extract

    original = extract.read_pdf_text
    extract.read_pdf_text = lambda path: "样例发票文本"
    try:
        current_id = ""
        for index in range(3):
            item = claim.model_copy(update={"claim_id": f"ASSIST-{index}"})
            audit = service.submit(item, Path("unused.pdf"))
            if index < 2:
                service.review(audit.audit_id, ReviewInput(
                    decision="reject", reviewer="财务", comment=review_comment,
                ))
            else:
                current_id = audit.audit_id
        return service, current_id
    finally:
        extract.read_pdf_text = original


def evaluate_assistant(
    service: AuditService, audit_id: str, questions: list[tuple[str, str]], output: Path
) -> dict:
    """统计期望工具是否出现，并保存逐题记录与汇总。"""
    audit = service.get(audit_id)
    cases = []
    for question, expected in questions:
        result = ask_assistant(service, audit, question)
        cases.append({
            "question": question, "expected_tool": expected,
            "hit": expected in [step.tool for step in result.steps],
            "answer": result.answer, "steps": [step.model_dump() for step in result.steps],
            "llm_calls": result.llm_calls,
        })
    count = len(cases)
    metrics = {
        "tool_hit_rate": sum(case["hit"] for case in cases) / count if count else 0,
        "average_steps": sum(len(case["steps"]) for case in cases) / count if count else 0,
        "average_llm_calls": sum(case["llm_calls"] for case in cases) / count if count else 0,
        "step_limit_exceeded": sum(case["llm_calls"] > MAX_STEPS for case in cases),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"metrics": metrics, "cases": cases}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"工具选择命中率：{metrics['tool_hit_rate']:.1%}")
    print(f"平均步数：{metrics['average_steps']:.2f}")
    print(f"平均模型调用次数：{metrics['average_llm_calls']:.2f}")
    print(f"超出步数上限的次数：{metrics['step_limit_exceeded']}")
    print(f"结果已保存：{output}")
    return metrics


def main() -> None:
    """手动运行时才创建真实模型客户端。"""
    with tempfile.TemporaryDirectory() as directory:
        service, audit_id = seed_service(Path(directory) / "audit.db")
        service.client = RateLimitedClient(create_client())
        output = Path(__file__).resolve().parent / "results" / f"assistant_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        evaluate_assistant(service, audit_id, QUESTIONS, output)


if __name__ == "__main__":
    main()

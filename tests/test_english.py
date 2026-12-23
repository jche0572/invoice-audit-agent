"""英文版（APP_LANG=en）冒烟测试。

语言在导入时确定，所以在子进程里设置 APP_LANG=en 运行，不影响其他中文测试。
"""

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SCRIPT = textwrap.dedent(
    """
    import json, re, sys
    from pathlib import Path

    from data.generate import generate
    from app.i18n import IS_EN
    from app.graph.audit import build_graph
    from app.schemas import Claim, Decision, Judgment, Label
    from app.tools import run_all_checks, suggest_decision
    from app.tools.duplicate_check import load_history
    from app.tools.policy_lookup import get_policy, load_policies

    out = Path(sys.argv[1])
    generate(40, 11, 0.6, out, difficulty="mixed", balanced=True)
    claims = [Claim.model_validate_json(line) for line in (out / "claims.jsonl").read_text().splitlines()]
    labels = {l.claim_id: l for l in (Label.model_validate_json(x) for x in (out / "labels.jsonl").read_text().splitlines())}
    history = load_history(out / "reimbursed_history.json")

    class FakeClient:
        model = "fake"
        def __init__(self, label):
            self.label = label
        def generate_json(self, prompt, schema, pdf_bytes=None):
            if schema.__name__ == "Invoice":
                return self.label.invoice.model_dump_json()
            return Judgment(summary="Checked.", reasons=["Checked against policy."], escalate=False,
                            escalate_reason=None).model_dump_json()

    has_cjk = re.compile(r"[\\u4e00-\\u9fff]")
    mismatched, chinese = 0, []
    for claim in claims:
        label = labels[claim.claim_id]
        findings = run_all_checks(label.invoice, claim, history)
        if suggest_decision(findings) != label.expected_decision:
            mismatched += 1
        report = build_graph(FakeClient(label)).invoke(
            {"claim": claim, "pdf_path": out / claim.invoice_file, "history": history})["report"]
        texts = [f.message for f in report.findings] + list(report.policy_texts.values())
        texts += [report.review_reason or ""]
        chinese += [text for text in texts if has_cjk.search(text)]
    print(json.dumps({
        "is_en": IS_EN,
        "mismatched": mismatched,
        "chinese": chinese[:3],
        "policies": sorted(load_policies()),
        "p05": get_policy("P05"),
    }))
    """
)


def test_english_edition(tmp_path: Path) -> None:
    env = {**os.environ, "APP_LANG": "en", "PYTHONPATH": str(ROOT)}
    env.pop("POLICY_CONFIG", None)
    result = subprocess.run(
        [sys.executable, "-c", SCRIPT, str(tmp_path / "generated")],
        cwd=ROOT, env=env, capture_output=True, text=True, check=True,
    )
    data = json.loads(result.stdout.strip().splitlines()[-1])
    assert data["is_en"] is True
    assert data["mismatched"] == 0
    assert data["chinese"] == []
    assert data["policies"] == [f"P{i:02d}" for i in range(1, 15)]
    assert data["p05"].startswith("P05 Meals: ")
    assert "$80" in data["p05"]


P14_SCRIPT = textwrap.dedent(
    """
    import json, re, sys
    from pathlib import Path

    from data.generate import generate
    from app.extraction.crosscheck import KeyFields, lowercase_amount
    from app.graph.audit import build_graph
    from app.schemas import Claim, Judgment, Label
    from app.tools.duplicate_check import load_history

    out = Path(sys.argv[1])
    generate(40, 7, 0.6, out, difficulty="mixed", balanced=True)
    claims = [Claim.model_validate_json(line) for line in (out / "claims.jsonl").read_text().splitlines()]
    labels = {l.claim_id: l for l in (Label.model_validate_json(x) for x in (out / "labels.jsonl").read_text().splitlines())}
    history = load_history(out / "reimbursed_history.json")

    class FakeClient:
        model = "fake"
        def __init__(self, label, second_total=None):
            self.label = label
            self.second_total = second_total
        def generate_json(self, prompt, schema, pdf_bytes=None, mime_type="application/pdf"):
            invoice = self.label.invoice
            if schema.__name__ == "Invoice":
                return invoice.model_dump_json()
            if schema is KeyFields:
                total = invoice.total_amount if self.second_total is None else self.second_total
                return KeyFields(invoice_no_large=invoice.invoice_no,
                                 total_amount_lowercase=f"${total:,.2f}",
                                 total_amount_uppercase="").model_dump_json()
            return Judgment(summary="Checked.", reasons=["Checked against policy."], escalate=False,
                            escalate_reason=None).model_dump_json()

    def run(claim, client):
        return build_graph(client).invoke(
            {"claim": claim, "pdf_path": out / claim.invoice_file, "history": history})["report"]

    wrong, p14 = [], 0
    for claim in claims:
        label = labels[claim.claim_id]
        report = run(claim, FakeClient(label))
        p14 += any(f.policy == "P14" for f in report.findings)
        if report.decision != label.expected_decision:
            wrong.append(claim.claim_id)

    # 第二次读出的总额不同：必须转人工，提示用英文。
    from app.extraction.pdf_text import read_pdf_text
    scanned = next(c for c in claims if labels[c.claim_id].expected_decision.value == "approve"
                   and not read_pdf_text(out / c.invoice_file))
    label = labels[scanned.claim_id]
    bad = run(scanned, FakeClient(label, second_total=label.invoice.total_amount + 10))
    messages = [f.message for f in bad.findings if f.policy == "P14"]
    print(json.dumps({
        "wrong": wrong, "p14": p14,
        "bad_decision": bad.decision.value, "messages": messages,
        "cjk": [m for m in messages if re.search(r"[\\u4e00-\\u9fff]", m)],
        "dollar": float(lowercase_amount("$1,234.50")),
        "aud": float(lowercase_amount("AUD 99.00")),
    }))
    """
)


def test_english_p14_crosscheck(tmp_path: Path) -> None:
    """英文版 P14 只核对号码和总额：读数一致不误报，不一致转人工，提示为英文。"""
    env = {**os.environ, "APP_LANG": "en", "PYTHONPATH": str(ROOT)}
    env.pop("POLICY_CONFIG", None)
    result = subprocess.run(
        [sys.executable, "-c", P14_SCRIPT, str(tmp_path / "generated")],
        cwd=ROOT, env=env, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    data = json.loads(result.stdout.strip().splitlines()[-1])
    assert data["wrong"] == []
    assert data["p14"] == 0
    assert data["bad_decision"] == "human_review"
    assert data["messages"] and data["cjk"] == []
    assert data["dollar"] == 1234.5
    assert data["aud"] == 99.0


MCP_SCRIPT = textwrap.dedent(
    """
    import asyncio, json, re, sys
    from pathlib import Path

    from mcp import Client
    from app.mcp_server import create_server, open_readonly_service
    from eval.eval_assistant import seed_service

    db = Path(sys.argv[1]) / "audit.db"
    seeded, audit_id = seed_service(db, review_comment="Wrong category, keep the rejection.")
    employee = seeded.get(audit_id).employee
    service = open_readonly_service(db, db.parent / "history.json")

    async def main():
        async with Client(create_server(service), raise_exceptions=True) as client:
            tools = (await client.list_tools()).tools
            shown = [client.instructions]
            shown += [f"{x.title} {x.description} {json.dumps(x.input_schema, ensure_ascii=False)}" for x in tools]
            replies = {}
            for key, name, args in [
                ("history", "employee_history", {"employee": employee}),
                ("similar", "similar_reviews", {"policy_id": "P10"}),
                ("policy", "get_policy", {"policy_id": "P05"}),
                ("report", "get_report", {"claim_id": audit_id}),
                ("missing_claim", "get_report", {"claim_id": "nope"}),
                ("missing_policy", "get_policy", {"policy_id": "P99"}),
                ("missing_employee", "employee_history", {"employee": " "}),
            ]:
                replies[key] = (await client.call_tool(name, args)).content[0].text
            return [x.name for x in tools], shown, replies

    names, shown, replies = asyncio.run(main())
    # 种子数据的理由是固定中文，只检查服务自己写的文字。
    own = shown + [text for key, text in replies.items() if key != "report"]
    print(json.dumps({"names": names, "replies": replies,
                      "chinese": [x for x in own if re.search(r"[\\u4e00-\\u9fff]", x)]}))
    """
)


def test_english_mcp_server(tmp_path: Path) -> None:
    """英文版 MCP：工具说明、参数说明和查询结果都是英文。"""
    env = {**os.environ, "APP_LANG": "en", "PYTHONPATH": str(ROOT)}
    env.pop("POLICY_CONFIG", None)
    result = subprocess.run(
        [sys.executable, "-c", MCP_SCRIPT, str(tmp_path)],
        cwd=ROOT, env=env, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout.strip().splitlines()[-1])
    assert set(data["names"]) == {"get_report", "employee_history", "similar_reviews", "get_policy"}
    assert data["chinese"] == []
    replies = data["replies"]
    assert replies["report"].startswith("Claim ASSIST-2; decision: Needs human review")
    assert "ASSIST-0; reviewer decision: Rejected" in replies["similar"]
    assert "$80" in replies["policy"]
    assert "not found" in replies["missing_claim"]

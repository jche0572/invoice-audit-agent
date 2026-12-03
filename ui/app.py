"""报销提交和人工复核界面。

输入报销信息、PDF 与复核意见；通过 HTTP API 展示进度和报告。
"""

import json
import os
from datetime import date
from pathlib import Path

import requests
import streamlit as st


# ---------- 接口与样例 ----------

API_URL = os.getenv("API_URL", "http://localhost:8000").rstrip("/")
ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "data" / "generated" / "claims.jsonl"
DECISIONS = {"approve": "通过", "reject": "驳回", "human_review": "待人工复核"}


def request(method: str, path: str, **kwargs) -> dict | list | None:
    """统一显示接口错误，避免页面因服务未启动而中断。"""
    try:
        response = requests.request(method, f"{API_URL}{path}", timeout=90, **kwargs)
        response.raise_for_status()
        return response.json()
    except requests.RequestException as exc:
        st.error(f"接口请求失败：{exc}")
        return None


def show_report(report: dict) -> None:
    """把代码发现、制度原文、模型理由和抽取结果一起展示。"""
    st.markdown(f"### 结论：{DECISIONS[report['decision']]}")
    st.write(report["summary"])
    if report.get("review_reason"):
        st.write(f"复核原因：{report['review_reason']}")
    st.markdown("**核对发现**")
    for finding in report["findings"]:
        st.write(f"{finding['policy']}：{finding['message']}")
    if not report["findings"]:
        st.write("未发现违反制度的情况")
    st.markdown("**理由与制度原文**")
    for reason in report["reasons"]:
        st.write(reason)
    for policy, text in report["policy_texts"].items():
        st.write(f"{policy}：{text}")
    st.markdown("**发票抽取**")
    extraction = report["extraction"]
    if extraction["invoice"]:
        st.json(extraction["invoice"])
    else:
        st.write(extraction["error"] or "发票字段抽取失败")
    if report.get("review"):
        review = report["review"]
        st.markdown("**人工复核留痕**")
        st.write(f"{review['reviewer']} · {DECISIONS[review['decision']]} · {review['reviewed_at']}")
        st.write(review["comment"])
        st.caption(f"原结论：{DECISIONS[review['original_decision']]}")


# ---------- 提交报销 ----------


def submit_tab() -> None:
    samples = []
    if SAMPLES.exists():
        samples = [json.loads(line) for line in SAMPLES.read_text(encoding="utf-8").splitlines() if line]
    choices = ["手动填写"] + [sample["claim_id"] for sample in samples]
    selected = st.selectbox("用样例数据", choices)
    sample = next((row for row in samples if row["claim_id"] == selected), {})
    sample_pdf = ROOT / "data" / "generated" / sample.get("invoice_file", "") if sample else None
    if sample and sample_pdf and not sample_pdf.exists():
        st.warning("样例 PDF 不存在，请手动上传。")

    with st.form("claim_form"):
        claim_id = st.text_input("报销单编号", value=sample.get("claim_id", ""))
        employee = st.text_input("员工", value=sample.get("employee", ""))
        department = st.text_input("部门", value=sample.get("department", ""))
        submit_date = st.date_input("提交日期", value=date.fromisoformat(sample.get("submit_date", date.today().isoformat())))
        categories = ["餐饮", "住宿", "交通", "办公用品"]
        category = st.selectbox("费用类别", categories, index=categories.index(sample.get("category", "餐饮")))
        claim_amount = st.number_input("报销金额（元）", min_value=0.0, value=float(sample.get("claim_amount", 0)), step=0.01)
        invoice_no = st.text_input("发票号码", value=sample.get("invoice_no", ""))
        attendees = st.number_input("就餐人数（餐饮）", min_value=0, value=sample.get("attendees") or 0)
        city = st.text_input("入住城市（住宿）", value=sample.get("city") or "")
        nights = st.number_input("入住晚数（住宿）", min_value=0, value=sample.get("nights") or 0)
        uploaded = st.file_uploader("发票 PDF", type="pdf")
        submitted = st.form_submit_button("提交审核")

    if submitted:
        if uploaded is None and not (sample_pdf and sample_pdf.exists()):
            st.error("请上传发票 PDF。")
            return
        claim = {
            "claim_id": claim_id, "employee": employee, "department": department,
            "submit_date": submit_date.isoformat(), "category": category,
            "claim_amount": claim_amount, "invoice_no": invoice_no,
            "attendees": attendees or None, "city": city or None, "nights": nights or None,
        }
        # 样例 PDF 和上传文件都按同一 multipart 接口提交。
        pdf_bytes = uploaded.getvalue() if uploaded else sample_pdf.read_bytes()
        filename = uploaded.name if uploaded else sample_pdf.name
        result = request("POST", "/audits", data={"claim": json.dumps(claim, ensure_ascii=False)},
                         files={"file": (filename, pdf_bytes, "application/pdf")})
        if result:
            st.success(f"审核编号：{result['audit_id']}")
            show_report(result["pending"] or result["report"])

    st.markdown("### 已提交审核")
    audits = request("GET", "/audits")
    if audits:
        for audit in audits:
            with st.expander(f"{audit['claim_id']} · {audit['audit_id']} · {audit['status']}"):
                show_report(audit["pending"] or audit["report"])


# ---------- 人工复核 ----------


def review_tab() -> None:
    audits = request("GET", "/audits", params={"status": "pending_review"})
    if audits is None:
        return
    if not audits:
        st.info("目前没有待复核单据。")
        return
    for audit in audits:
        with st.expander(f"{audit['claim_id']} · {audit['audit_id']}", expanded=True):
            show_report(audit["pending"])
            with st.form(f"review_{audit['audit_id']}"):
                reviewer = st.text_input("复核人")
                decision = st.radio("人工决定", ["通过", "驳回"], horizontal=True)
                comment = st.text_area("复核意见")
                submitted = st.form_submit_button("提交复核")
            if submitted:
                result = request("POST", f"/audits/{audit['audit_id']}/review", json={
                    "reviewer": reviewer, "decision": "approve" if decision == "通过" else "reject",
                    "comment": comment,
                })
                if result:
                    # 刷新后这张单会从待复核列表消失；toast 能跨刷新保留提示。
                    st.toast(f"{audit['claim_id']} 复核已完成，可在「提交报销」页的已提交审核中查看。")
                    st.rerun()


# ---------- 页面 ----------


st.title("财务单据核对")
submit_page, review_page = st.tabs(["提交报销", "待复核"])
with submit_page:
    submit_tab()
with review_page:
    review_tab()

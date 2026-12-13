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
STATUSES = {"pending_review": "待复核", "done": "已完成"}
# 与 data/generate.py 的 EMPLOYEES 一致。streamlit 只把 ui/ 放进导入路径，不能直接 import data。
EMPLOYEES = ["张伟", "李娜", "王强", "刘洋", "陈静", "杨帆", "赵磊", "黄敏", "周杰", "吴婷"]
REVIEWERS = ["王芳", "孙丽"]
INVOICE_FIELDS = {"invoice_no": "发票号码", "issue_date": "开票日期", "seller": "销售方",
                  "buyer": "购买方", "item": "项目名称", "pre_tax_amount": "不含税金额",
                  "tax_rate": "税率", "tax_amount": "税额", "total_amount": "价税合计"}
# 复核助手的工具名在界面上显示为中文。
TOOL_LABELS = {"get_report": "查本单报告", "employee_history": "查员工历史", "similar_reviews": "查同类复核案例", "get_policy": "查制度原文"}


def request(method: str, path: str, error_message: str | None = None, **kwargs) -> dict | list | None:
    """统一显示接口错误，避免页面因服务未启动而中断。"""
    try:
        response = requests.request(method, f"{API_URL}{path}", timeout=90, **kwargs)
        if not response.ok:
            detail = response.json().get("detail")
            st.error(error_message or (detail if isinstance(detail, str) else "接口请求失败，请检查输入后重试。"))
            return None
        return response.json()
    except (requests.RequestException, ValueError):
        st.error(error_message or "接口请求失败，请确认服务已启动并重试。")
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
        st.write("发票自动识别失败，请人工核对发票原件。")
    if report.get("review"):
        review = report["review"]
        st.markdown("**人工复核留痕**")
        st.write(f"{review['reviewer']} · {DECISIONS[review['decision']]} · {review['reviewed_at']}")
        st.write(review["comment"])
        st.caption(f"原结论：{DECISIONS[review['original_decision']]}")


# ---------- 提交报销 ----------


def submit_tab(employee: str) -> None:
    samples = []
    if SAMPLES.exists():
        samples = [row for line in SAMPLES.read_text(encoding="utf-8").splitlines()
                   if line and (row := json.loads(line)).get("employee") == employee]
    choices = ["手动填写"] + [sample["claim_id"] for sample in samples]
    selected = st.selectbox("用样例数据", choices)
    sample = next((row for row in samples if row["claim_id"] == selected), {})
    sample_pdf = ROOT / "data" / "generated" / sample.get("invoice_file", "") if sample else None
    if sample and sample_pdf and not sample_pdf.exists():
        st.warning("样例 PDF 不存在，请手动上传。")

    with st.form("claim_form"):
        claim_id = st.text_input("报销单编号", value=sample.get("claim_id", ""))
        st.text_input("员工", value=employee, disabled=True)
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


def my_audits_tab(employee: str) -> None:
    audits = request("GET", "/audits", params={"employee": employee})
    if audits == []:
        st.info("你还没有提交过报销。")
    if audits:
        for audit in audits:
            with st.expander(f"{audit['claim_id']} · {STATUSES[audit['status']]}"):
                show_report(audit["pending"] or audit["report"])


# ---------- 人工复核 ----------


def review_tab(reviewer: str) -> None:
    audits = request("GET", "/audits", params={"status": "pending_review"})
    if audits is None:
        return
    if not audits:
        st.info("目前没有待复核单据。")
        return
    for audit in audits:
        # 标题带上提交人，复核员一眼能看出是谁的单子。
        with st.expander(f"{audit['claim_id']} · 提交人：{audit.get('employee') or '未知'}", expanded=True):
            show_report(audit["pending"])
            with st.expander("更正识别字段"):
                with st.form(f"correction_{audit['audit_id']}"):
                    field = st.selectbox("字段", list(INVOICE_FIELDS), format_func=INVOICE_FIELDS.get)
                    corrected_value = st.text_input("原件上的正确值")
                    corrected = st.form_submit_button("记录更正")
                if corrected:
                    result = request("POST", f"/audits/{audit['audit_id']}/corrections", json={
                        "reviewer": reviewer, "field": field, "corrected_value": corrected_value,
                    })
                    if result:
                        st.success("已记录，用于后续核对质量")
            with st.form(f"assistant_{audit['audit_id']}"):
                question = st.text_input(
                    "问复核助手",
                    placeholder="例如：这个员工以前有没有类似的单？同类情况以前是怎么处理的？",
                )
                asked = st.form_submit_button("提问")
            if asked and question.strip():
                answer = request(
                    "POST", f"/audits/{audit['audit_id']}/assistant",
                    json={"question": question.strip()},
                    error_message="复核助手暂时不可用，请稍后再试",
                )
                if answer:
                    st.session_state[f"assistant_{audit['audit_id']}"] = answer
            answer = st.session_state.get(f"assistant_{audit['audit_id']}")
            if answer:
                st.write(answer["answer"])
                with st.expander("助手查了什么"):
                    for step in answer["steps"]:
                        args = "、".join(str(value) for value in step["args"].values() if value)
                        st.markdown(f"**{TOOL_LABELS.get(step['tool'], step['tool'])}**" + (f"（{args}）" if args else ""))
                        st.write(step["result"])
                st.caption("助手只提供参考，结论由复核员决定。")
            with st.form(f"review_{audit['audit_id']}"):
                st.write(f"复核人：{reviewer}")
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
                    st.toast(f"{audit['claim_id']} 复核已完成。")
                    st.rerun()


# ---------- 页面 ----------


st.title("财务单据核对")
identity = st.sidebar.selectbox(
    "当前身份",
    [f"员工 · {name}" for name in EMPLOYEES] + [f"财务复核 · {name}" for name in REVIEWERS],
)
st.sidebar.caption("演示用身份切换；正式上线时身份来自公司统一登录。")
role, name = identity.split(" · ", 1)
if role == "员工":
    submit_page, mine_page = st.tabs(["提交报销", "我的报销"])
    with submit_page:
        submit_tab(name)
    with mine_page:
        my_audits_tab(name)
else:
    (review_page,) = st.tabs(["待复核"])
    with review_page:
        review_tab(name)

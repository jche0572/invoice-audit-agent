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

# 语言与 app/i18n.py 一致：APP_LANG=en 为英文版。streamlit 只把 ui/ 放进导入路径，这里单独判断。
IS_EN = os.getenv("APP_LANG", "zh").strip().lower().startswith("en")


def t(zh: str, en: str) -> str:
    return en if IS_EN else zh


DECISIONS = {"approve": t("通过", "Approved"), "reject": t("驳回", "Rejected"),
             "human_review": t("待人工复核", "Needs human review")}
STATUSES = {"pending_review": t("待复核", "Pending review"), "done": t("已完成", "Done")}
# 与 data/generate.py 的 EMPLOYEES 一致。streamlit 只把 ui/ 放进导入路径，不能直接 import data。
EMPLOYEES_ZH = ["张伟", "李娜", "王强", "刘洋", "陈静", "杨帆", "赵磊", "黄敏", "周杰", "吴婷"]
EMPLOYEES_EN = ["Olivia Smith", "Liam Nguyen", "Charlotte Brown", "Noah Wilson", "Amelia Taylor",
                "Jack Martin", "Isla Thompson", "Oliver White", "Mia Harris", "Ethan Walker"]
EMPLOYEES = EMPLOYEES_EN if IS_EN else EMPLOYEES_ZH
REVIEWERS = ["Grace Lee", "Henry Clark"] if IS_EN else ["王芳", "孙丽"]
# 复核助手的工具名在界面上显示为可读名称。
TOOL_LABELS = ({"get_report": "Read this claim's report", "employee_history": "Check employee history",
                "similar_reviews": "Find similar reviewed cases", "get_policy": "Read the policy text"} if IS_EN
               else {"get_report": "查本单报告", "employee_history": "查员工历史", "similar_reviews": "查同类复核案例", "get_policy": "查制度原文"})
# 报销类别的内部值保持中文，英文版只翻译显示。
CATEGORIES = ["餐饮", "住宿", "交通", "办公用品"]
CATEGORY_LABELS = (dict(zip(CATEGORIES, ["Meals", "Accommodation", "Transport", "Office supplies"])) if IS_EN
                   else {value: value for value in CATEGORIES})
INVOICE_FIELDS = ({"invoice_no": "Invoice number", "issue_date": "Invoice date", "seller": "Supplier",
                   "buyer": "Bill to", "item": "Description", "pre_tax_amount": "Amount excl. GST",
                   "tax_rate": "GST rate", "tax_amount": "GST", "total_amount": "Total incl. GST"} if IS_EN
                  else {"invoice_no": "发票号码", "issue_date": "开票日期", "seller": "销售方",
                        "buyer": "购买方", "item": "项目名称", "pre_tax_amount": "不含税金额",
                        "tax_rate": "税率", "tax_amount": "税额", "total_amount": "价税合计"})


def request(method: str, path: str, error_message: str | None = None, **kwargs) -> dict | list | None:
    """统一显示接口错误，避免页面因服务未启动而中断。"""
    try:
        response = requests.request(method, f"{API_URL}{path}", timeout=90, **kwargs)
        if not response.ok:
            detail = response.json().get("detail")
            st.error(error_message or (detail if isinstance(detail, str) else t("接口请求失败，请检查输入后重试。", "Request failed. Please check your input and try again.")))
            return None
        return response.json()
    except (requests.RequestException, ValueError):
        st.error(error_message or t("接口请求失败，请确认服务已启动并重试。", "Request failed. Please make sure the service is running and try again."))
        return None


def show_report(report: dict) -> None:
    """把代码发现、制度原文、模型理由和抽取结果一起展示。"""
    st.markdown(f"### {t('结论', 'Decision')}{t('：', ': ')}{DECISIONS[report['decision']]}")
    st.write(report["summary"])
    if report.get("review_reason"):
        st.write(f"{t('复核原因：', 'Why it needs review: ')}{report['review_reason']}")
    st.markdown(t("**核对发现**", "**Findings**"))
    for finding in report["findings"]:
        st.write(f"{finding['policy']}{t('：', ': ')}{finding['message']}")
    if not report["findings"]:
        st.write(t("未发现违反制度的情况", "No policy violations found"))
    st.markdown(t("**理由与制度原文**", "**Reasons and policy text**"))
    for reason in report["reasons"]:
        st.write(reason)
    for policy, text in report["policy_texts"].items():
        st.write(text if IS_EN else f"{policy}：{text}")
    st.markdown(t("**发票抽取**", "**Fields read from the invoice**"))
    extraction = report["extraction"]
    if extraction["invoice"]:
        st.json(extraction["invoice"])
    else:
        st.write(t("发票自动识别失败，请人工核对发票原件。", "The invoice could not be read automatically; please check the original."))
    if report.get("review"):
        review = report["review"]
        st.markdown(t("**人工复核留痕**", "**Human review record**"))
        st.write(f"{review['reviewer']} · {DECISIONS[review['decision']]} · {review['reviewed_at']}")
        st.write(review["comment"])
        st.caption(f"{t('原结论：', 'Original decision: ')}{DECISIONS[review['original_decision']]}")


# ---------- 提交报销 ----------


def submit_tab(employee: str) -> None:
    samples = []
    if SAMPLES.exists():
        samples = [row for line in SAMPLES.read_text(encoding="utf-8").splitlines()
                   if line and (row := json.loads(line)).get("employee") == employee]
    manual = t("手动填写", "Enter manually")
    choices = [manual] + [sample["claim_id"] for sample in samples]
    selected = st.selectbox(t("用样例数据", "Use a sample claim"), choices)
    sample = next((row for row in samples if row["claim_id"] == selected), {})
    sample_pdf = ROOT / "data" / "generated" / sample.get("invoice_file", "") if sample else None
    if sample and sample_pdf and not sample_pdf.exists():
        st.warning(t("样例 PDF 不存在，请手动上传。", "Sample PDF not found; please upload one."))

    with st.form("claim_form"):
        claim_id = st.text_input(t("报销单编号", "Claim ID"), value=sample.get("claim_id", ""))
        st.text_input(t("员工", "Employee"), value=employee, disabled=True)
        department = st.text_input(t("部门", "Department"), value=sample.get("department", ""))
        submit_date = st.date_input(t("提交日期", "Submission date"), value=date.fromisoformat(sample.get("submit_date", date.today().isoformat())),
                                    format=t("YYYY/MM/DD", "DD/MM/YYYY"))
        category = st.selectbox(t("费用类别", "Expense category"), CATEGORIES,
                                index=CATEGORIES.index(sample.get("category", "餐饮")),
                                format_func=lambda value: CATEGORY_LABELS[value])
        claim_amount = st.number_input(t("报销金额（元）", "Claim amount (AUD)"), min_value=0.0, value=float(sample.get("claim_amount", 0)), step=0.01)
        invoice_no = st.text_input(t("发票号码", "Invoice number"), value=sample.get("invoice_no", ""))
        attendees = st.number_input(t("就餐人数（餐饮）", "Attendees (meals)"), min_value=0, value=sample.get("attendees") or 0)
        city = st.text_input(t("入住城市（住宿）", "City (accommodation)"), value=sample.get("city") or "")
        nights = st.number_input(t("入住晚数（住宿）", "Nights (accommodation)"), min_value=0, value=sample.get("nights") or 0)
        uploaded = st.file_uploader(t("发票 PDF", "Invoice PDF"), type="pdf")
        submitted = st.form_submit_button(t("提交审核", "Submit for audit"))

    if submitted:
        if uploaded is None and not (sample_pdf and sample_pdf.exists()):
            st.error(t("请上传发票 PDF。", "Please upload the invoice PDF."))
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
            st.success(f"{t('审核编号：', 'Audit ID: ')}{result['audit_id']}")
            show_report(result["pending"] or result["report"])


def my_audits_tab(employee: str) -> None:
    audits = request("GET", "/audits", params={"employee": employee})
    if audits == []:
        st.info(t("你还没有提交过报销。", "You have not submitted any claims yet."))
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
        st.info(t("目前没有待复核单据。", "No claims are waiting for review."))
        return
    for audit in audits:
        # 标题带上提交人，复核员一眼能看出是谁的单子。
        with st.expander(f"{audit['claim_id']} · {t('提交人：', 'Submitted by: ')}{audit.get('employee') or t('未知', 'unknown')}", expanded=True):
            show_report(audit["pending"])
            with st.expander(t("更正识别字段", "Correct a recognised field")):
                with st.form(f"correction_{audit['audit_id']}"):
                    field = st.selectbox(t("字段", "Field"), list(INVOICE_FIELDS), format_func=INVOICE_FIELDS.get)
                    corrected_value = st.text_input(t("原件上的正确值", "Correct value on the original"))
                    corrected = st.form_submit_button(t("记录更正", "Record correction"))
                if corrected:
                    result = request("POST", f"/audits/{audit['audit_id']}/corrections", json={
                        "reviewer": reviewer, "field": field, "corrected_value": corrected_value,
                    })
                    if result:
                        st.success(t("已记录，用于后续核对质量", "Recorded; used to track reading quality"))
            with st.form(f"assistant_{audit['audit_id']}"):
                question = st.text_input(
                    t("问复核助手", "Ask the review assistant"),
                    placeholder=t("例如：这个员工以前有没有类似的单？同类情况以前是怎么处理的？",
                                  "e.g. Has this employee filed similar claims? How were similar cases handled?"),
                )
                asked = st.form_submit_button(t("提问", "Ask"))
            if asked and question.strip():
                answer = request(
                    "POST", f"/audits/{audit['audit_id']}/assistant",
                    json={"question": question.strip()},
                    error_message=t("复核助手暂时不可用，请稍后再试", "The review assistant is temporarily unavailable. Please try again later."),
                )
                if answer:
                    st.session_state[f"assistant_{audit['audit_id']}"] = answer
            answer = st.session_state.get(f"assistant_{audit['audit_id']}")
            if answer:
                st.write(answer["answer"])
                with st.expander(t("助手查了什么", "What the assistant looked up")):
                    for step in answer["steps"]:
                        args = t("、", ", ").join(str(value) for value in step["args"].values() if value)
                        st.markdown(f"**{TOOL_LABELS.get(step['tool'], step['tool'])}**" + ((f" ({args})" if IS_EN else f"（{args}）") if args else ""))
                        st.write(step["result"])
                st.caption(t("助手只提供参考，结论由复核员决定。", "The assistant only gives suggestions; the reviewer makes the decision."))
            with st.form(f"review_{audit['audit_id']}"):
                st.write(f"{t('复核人：', 'Reviewer: ')}{reviewer}")
                approve_label, reject_label = t("通过", "Approve"), t("驳回", "Reject")
                decision = st.radio(t("人工决定", "Decision"), [approve_label, reject_label], horizontal=True)
                comment = st.text_area(t("复核意见", "Review comment"))
                submitted = st.form_submit_button(t("提交复核", "Submit review"))
            if submitted:
                result = request("POST", f"/audits/{audit['audit_id']}/review", json={
                    "reviewer": reviewer, "decision": "approve" if decision == approve_label else "reject",
                    "comment": comment,
                })
                if result:
                    # 刷新后这张单会从待复核列表消失；toast 能跨刷新保留提示。
                    st.toast(t(f"{audit['claim_id']} 复核已完成。", f"Review of {audit['claim_id']} completed."))
                    st.rerun()


# ---------- 页面 ----------


EMPLOYEE_ROLE, REVIEWER_ROLE = t("员工", "Employee"), t("财务复核", "Finance reviewer")
st.title(t("财务单据核对", "Invoice Audit Agent"))
if IS_EN:
    st.caption("Demo with fictional sample invoices: the LLM reads each invoice and explains, rules make the decision, "
               "and uncertain claims go to human review. Pick a sample claim to try it.")
identity = st.sidebar.selectbox(
    t("当前身份", "Signed in as"),
    [f"{EMPLOYEE_ROLE} · {name}" for name in EMPLOYEES] + [f"{REVIEWER_ROLE} · {name}" for name in REVIEWERS],
)
st.sidebar.caption(t("演示用身份切换；正式上线时身份来自公司统一登录。",
                     "Demo role switcher; in production, identity would come from company single sign-on."))
role, name = identity.split(" · ", 1)
if role == EMPLOYEE_ROLE:
    submit_page, mine_page = st.tabs([t("提交报销", "Submit a claim"), t("我的报销", "My claims")])
    with submit_page:
        submit_tab(name)
    with mine_page:
        my_audits_tab(name)
else:
    (review_page,) = st.tabs([t("待复核", "Review queue")])
    with review_page:
        review_tab(name)

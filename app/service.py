"""持久化报销审核与人工复核。

输入报销单和 PDF，输出可查询、可恢复的 AuditStatus。
"""

import logging
import shutil
import sqlite3
import threading
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import uuid4

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from app.extraction.cache import ExtractionCache
from app.extraction.extract import extract_invoice
from app.graph.audit import build_graph
from app.llm import LLMClient
from app.i18n import t
from app.schemas import AuditReport, AuditStatus, Claim, Decision, Invoice, ReviewInput
from app.tools.duplicate_check import load_history


# ---------- 检查点白名单 ----------

# 暂停的流程存进 SQLite 时会带上我们自己的数据类型。读回时 LangGraph 只放行
# 白名单里的类型，防止有人改了数据库文件后借反序列化执行任意代码。
CHECKPOINT_TYPES = [
    ("app.schemas", name)
    for name in [
        "AuditReport", "Category", "Claim", "Decision", "ExtractionResult",
        "Finding", "Invoice", "Judgment", "ReviewRecord", "RunStats", "StepTrace",
    ]
]


# ---------- 服务 ----------


class AuditService:
    """用同一 SQLite 文件保存审核索引和 LangGraph 检查点。"""

    def __init__(self, client: LLMClient, db_path: Path, history_path: Path) -> None:
        self.client = client
        self.db_path = Path(db_path)
        self.history_path = Path(history_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        self.conn.execute("""CREATE TABLE IF NOT EXISTS audits (
            audit_id TEXT PRIMARY KEY, claim_id TEXT NOT NULL, invoice_no TEXT NOT NULL,
            status TEXT NOT NULL, final_decision TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            employee TEXT
        )""")
        self.conn.execute("""CREATE TABLE IF NOT EXISTS field_corrections (
            id INTEGER PRIMARY KEY AUTOINCREMENT, audit_id TEXT NOT NULL, invoice_file TEXT NOT NULL,
            field TEXT NOT NULL, model_value TEXT, corrected_value TEXT NOT NULL,
            reviewer TEXT NOT NULL, created_at TEXT NOT NULL
        )""")
        # 旧库保留原有审核记录，只补上员工列。
        if "employee" not in {row["name"] for row in self.conn.execute("PRAGMA table_info(audits)")}:
            self.conn.execute("ALTER TABLE audits ADD COLUMN employee TEXT")
        self.conn.commit()
        self.extraction_cache = ExtractionCache(self.db_path.parent / "extraction_cache.db")
        self.graph = build_graph(
            client, SqliteSaver(self.conn, serde=JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_TYPES)),
            pause_for_review=True, cache=self.extraction_cache,
        )

    def _history(self) -> dict[str, str]:
        """历史报销和本服务已通过的发票都参加 P02 查重。"""
        history = load_history(self.history_path) if self.history_path.exists() else {}
        rows = self.conn.execute(
            "SELECT invoice_no, claim_id FROM audits WHERE final_decision = ?", (Decision.APPROVE.value,)
        )
        history.update({row["invoice_no"]: row["claim_id"] for row in rows})
        return history

    def _log_stats(self, report: AuditReport) -> None:
        """完成审核后只在服务器日志记录运维用量。"""
        if report.stats is not None:
            stats = report.stats
            logging.getLogger(__name__).info(
                "审核完成 claim_id=%s seconds=%.3f llm_calls=%s total_tokens=%s",
                report.claim_id, stats.total_seconds, stats.llm_calls,
                stats.input_tokens + stats.output_tokens,
            )

    def _status(self, row: sqlite3.Row) -> AuditStatus:
        config = {"configurable": {"thread_id": row["audit_id"]}}
        snapshot = self.graph.get_state(config)
        claim = Claim.model_validate(snapshot.values["claim"])
        pending = AuditReport.model_validate(snapshot.interrupts[0].value) if snapshot.interrupts else None
        report = AuditReport.model_validate(snapshot.values["report"]) if row["status"] == "done" else None
        return AuditStatus(
            audit_id=row["audit_id"], claim_id=row["claim_id"], employee=row["employee"],
            claim_amount=claim.claim_amount, status=row["status"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]), report=report, pending=pending,
        )

    def submit(self, claim: Claim, pdf_path: Path) -> AuditStatus:
        """审核新单；只有转人工的单据会停在检查点。"""
        with self.lock:
            audit_id = uuid4().hex
            upload_path = self.db_path.parent / "uploads" / f"{audit_id}{Path(pdf_path).suffix.lower()}"
            if Path(pdf_path).exists():
                upload_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(pdf_path, upload_path)
                pdf_path = upload_path
            now = datetime.now(timezone.utc).isoformat()
            history = self._history()
            config = {"configurable": {"thread_id": audit_id}}
            result = self.graph.invoke({"claim": claim, "pdf_path": Path(pdf_path), "history": history}, config)
            pending = bool(self.graph.get_state(config).interrupts)
            decision = None if pending else result["report"].decision.value
            self.conn.execute(
                """INSERT INTO audits (audit_id, claim_id, invoice_no, status, final_decision,
                   created_at, updated_at, employee) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (audit_id, claim.claim_id, claim.invoice_no, "pending_review" if pending else "done", decision, now, now, claim.employee),
            )
            self.conn.commit()
            if not pending:
                self._log_stats(result["report"])
            return self._status(self.conn.execute("SELECT * FROM audits WHERE audit_id = ?", (audit_id,)).fetchone())

    def get(self, audit_id: str) -> AuditStatus:
        """从检查点读取报告，不在索引表中重复存储报告。"""
        with self.lock:
            row = self.conn.execute("SELECT * FROM audits WHERE audit_id = ?", (audit_id,)).fetchone()
            if row is None:
                raise KeyError(audit_id)
            return self._status(row)

    def find(self, reference: str) -> AuditStatus:
        """优先按审核编号查找，否则返回报销单最近一次审核。"""
        with self.lock:
            row = self.conn.execute("SELECT * FROM audits WHERE audit_id = ?", (reference,)).fetchone()
            if row is None:
                row = self.conn.execute(
                    "SELECT * FROM audits WHERE claim_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                    (reference,),
                ).fetchone()
            if row is None:
                raise KeyError(reference)
            return self._status(row)

    def list_audits(self, status: str | None = None, employee: str | None = None) -> list[AuditStatus]:
        """按时间倒序列出审核，可筛选状态和员工。"""
        with self.lock:
            filters = []
            params = []
            if status is not None:
                filters.append("status = ?")
                params.append(status)
            if employee is not None:
                filters.append("employee = ?")
                params.append(employee)
            where = f" WHERE {' AND '.join(filters)}" if filters else ""
            rows = self.conn.execute(f"SELECT * FROM audits{where} ORDER BY created_at DESC", params).fetchall()
            return [self._status(row) for row in rows]

    def employee_audits(self, employee: str, exclude_id: str) -> list[tuple[AuditStatus, Claim]]:
        """从索引筛员工，再从检查点读取每张单的类别和金额。"""
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM audits WHERE employee = ? AND audit_id != ? ORDER BY created_at DESC",
                (employee, exclude_id),
            ).fetchall()
            audits = []
            for row in rows:
                snapshot = self.graph.get_state({"configurable": {"thread_id": row["audit_id"]}})
                audits.append((self._status(row), Claim.model_validate(snapshot.values["claim"])))
            return audits

    def similar_reviews(self, policy_id: str, exclude_id: str) -> list[AuditStatus]:
        """只取已人工复核、且原始发现含指定条款的最近五张单。"""
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM audits WHERE status = 'done' AND audit_id != ? ORDER BY updated_at DESC",
                (exclude_id,),
            ).fetchall()
            matches = []
            for row in rows:
                audit = self._status(row)
                if audit.report.review is not None and any(
                    finding.policy == policy_id for finding in audit.report.findings
                ):
                    matches.append(audit)
                    if len(matches) == 5:
                        break
            return matches

    def review(self, audit_id: str, review: ReviewInput) -> AuditStatus:
        """只有待复核单据可以用人工决定恢复。"""
        review = ReviewInput.model_validate(review)
        with self.lock:
            row = self.conn.execute("SELECT * FROM audits WHERE audit_id = ?", (audit_id,)).fetchone()
            if row is None:
                raise KeyError(audit_id)
            if review.reviewer == row["employee"]:
                raise ValueError(t("不能复核自己提交的报销单", "You cannot review a claim you submitted"))
            if row["status"] != "pending_review":
                raise ValueError(t("该审核不在待复核状态", "This audit is not waiting for review"))
            if review.decision == Decision.APPROVE:
                # 待复核单据可同时提交；批准前再查重，避免两单先后通过。
                approved = self.conn.execute(
                    "SELECT claim_id FROM audits WHERE invoice_no = ? AND final_decision = 'approve' AND audit_id != ?",
                    (row["invoice_no"], audit_id),
                ).fetchone()
                if approved is not None:
                    raise ValueError(t(
                        f"发票 {row['invoice_no']} 已在报销单 {approved['claim_id']} 通过，不能重复通过",
                        f"Invoice {row['invoice_no']} was already approved on claim {approved['claim_id']}",
                    ))
            config = {"configurable": {"thread_id": audit_id}}
            result = self.graph.invoke(Command(resume=review.model_dump(mode="json")), config)
            report = result["report"]
            self.conn.execute(
                "UPDATE audits SET status = 'done', final_decision = ?, updated_at = ? WHERE audit_id = ?",
                (report.decision.value, datetime.now(timezone.utc).isoformat(), audit_id),
            )
            self.conn.commit()
            self._log_stats(report)
            return self._status(self.conn.execute("SELECT * FROM audits WHERE audit_id = ?", (audit_id,)).fetchone())

    # ---------- 字段更正 ----------

    def invoice_path(self, audit_id: str) -> Path:
        """优先返回上传原件；样例路径只能指向项目 data 目录。"""
        with self.lock:
            row = self.conn.execute("SELECT * FROM audits WHERE audit_id = ?", (audit_id,)).fetchone()
            if row is None:
                raise KeyError(audit_id)
            uploads = list((self.db_path.parent / "uploads").glob(f"{audit_id}.*"))
            if uploads:
                return uploads[0]
            snapshot = self.graph.get_state({"configurable": {"thread_id": audit_id}})
            claim = Claim.model_validate(snapshot.values["claim"])
            data_root = Path(__file__).resolve().parents[1] / "data"
            candidate = (data_root / "generated" / claim.invoice_file).resolve()
            if candidate.is_relative_to(data_root.resolve()) and candidate.is_file():
                return candidate
            raise FileNotFoundError(audit_id)

    def extract(self, path: Path):
        """预识别和正式审核共用文件内容缓存。"""
        return extract_invoice(path, self.client, cache=self.extraction_cache)

    def record_correction(self, audit_id: str, reviewer: str, field: str, corrected_value: str) -> dict:
        """记录复核员对九个发票字段的原件核对结果。"""
        if field not in Invoice.model_fields:
            raise ValueError(t("只能更正发票识别字段", "Only the recognised invoice fields can be corrected"))
        reviewer, corrected_value = reviewer.strip(), corrected_value.strip()
        if not reviewer or not corrected_value:
            raise ValueError(t("复核人和更正值不能为空", "Reviewer and corrected value cannot be empty"))
        if field in {"pre_tax_amount", "tax_rate", "tax_amount", "total_amount"}:
            try:
                if not Decimal(corrected_value).is_finite():
                    raise InvalidOperation
            except InvalidOperation as exc:
                raise ValueError(t("金额或税率须填写数字", "Amounts and the GST rate must be numbers")) from exc
        if field == "issue_date":
            try:
                date.fromisoformat(corrected_value)
            except ValueError as exc:
                raise ValueError(t("开票日期须填写 YYYY-MM-DD", "The invoice date must be YYYY-MM-DD")) from exc
        with self.lock:
            row = self.conn.execute("SELECT * FROM audits WHERE audit_id = ?", (audit_id,)).fetchone()
            if row is None:
                raise KeyError(audit_id)
            if reviewer == row["employee"]:
                raise ValueError(t("不能复核自己提交的报销单", "You cannot review a claim you submitted"))
            if row["status"] != "pending_review":
                raise ValueError(t("该审核不在待复核状态", "This audit is not waiting for review"))
            snapshot = self.graph.get_state({"configurable": {"thread_id": audit_id}})
            claim = Claim.model_validate(snapshot.values["claim"])
            uploads = list((self.db_path.parent / "uploads").glob(f"{audit_id}.*"))
            invoice_file = str(uploads[0] if uploads else claim.invoice_file)
            extraction = snapshot.values["extraction"]
            invoice = extraction.invoice if hasattr(extraction, "invoice") else extraction["invoice"]
            model_value = getattr(invoice, field, None) if invoice is not None else None
            if isinstance(invoice, dict):
                model_value = invoice.get(field)
            now = datetime.now(timezone.utc).isoformat()
            cursor = self.conn.execute(
                """INSERT INTO field_corrections
                   (audit_id, invoice_file, field, model_value, corrected_value, reviewer, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (audit_id, invoice_file, field, str(model_value) if model_value is not None else None,
                 corrected_value, reviewer, now),
            )
            self.conn.commit()
            return dict(self.conn.execute("SELECT * FROM field_corrections WHERE id = ?", (cursor.lastrowid,)).fetchone())

    def list_corrections(self) -> list[dict]:
        """按时间顺序列出更正，供评测标注导出。"""
        with self.lock:
            return [dict(row) for row in self.conn.execute("SELECT * FROM field_corrections ORDER BY created_at, id")]

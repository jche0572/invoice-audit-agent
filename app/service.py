"""持久化报销审核与人工复核。

输入报销单和 PDF，输出可查询、可恢复的 AuditStatus。
"""

import logging
import shutil
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from app.extraction.cache import ExtractionCache
from app.graph.audit import build_graph
from app.llm import LLMClient
from app.i18n import t
from app.schemas import AuditReport, AuditStatus, Claim, Decision, ReviewInput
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
        # 旧库保留原有审核记录，只补上员工列。
        if "employee" not in {row["name"] for row in self.conn.execute("PRAGMA table_info(audits)")}:
            self.conn.execute("ALTER TABLE audits ADD COLUMN employee TEXT")
        self.conn.commit()
        self.graph = build_graph(
            client, SqliteSaver(self.conn, serde=JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_TYPES)),
            pause_for_review=True, cache=ExtractionCache(self.db_path.parent / "extraction_cache.db"),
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
        pending = AuditReport.model_validate(snapshot.interrupts[0].value) if snapshot.interrupts else None
        report = AuditReport.model_validate(snapshot.values["report"]) if row["status"] == "done" else None
        return AuditStatus(
            audit_id=row["audit_id"], claim_id=row["claim_id"], employee=row["employee"], status=row["status"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]), report=report, pending=pending,
        )

    def submit(self, claim: Claim, pdf_path: Path) -> AuditStatus:
        """审核新单；只有转人工的单据会停在检查点。"""
        with self.lock:
            audit_id = uuid4().hex
            upload_path = self.db_path.parent / "uploads" / f"{audit_id}.pdf"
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

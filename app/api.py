"""报销审核 HTTP 接口。

输入报销单 JSON 和 PDF、复核意见，输出审核进度与报告。
"""

import json
import tempfile
import threading
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, ValidationError

from app.assistant import AssistantAnswer, ask_assistant
from app.llm import GeminiClient
from app.schemas import AuditStatus, Claim, ReviewInput
from app.service import AuditService


# ---------- 路径 ----------

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "data" / "runtime"
HISTORY = ROOT / "data" / "generated" / "reimbursed_history.json"


# ---------- 接口 ----------


def create_app(service: AuditService | None = None) -> FastAPI:
    """可注入假客户端服务；默认服务直到请求时才读取模型密钥。"""
    app = FastAPI(title="财务单据核对 Agent")
    current_service = service
    service_lock = threading.Lock()

    class AssistantQuestion(BaseModel):
        question: str

    class CorrectionInput(BaseModel):
        reviewer: str
        field: str
        corrected_value: str

    def get_service() -> AuditService:
        nonlocal current_service
        if current_service is None:
            # 并发首请求只创建一份 SQLite 连接和检查点服务。
            with service_lock:
                if current_service is None:
                    try:
                        current_service = AuditService(GeminiClient(), RUNTIME / "audit.db", HISTORY)
                    except ValueError as exc:
                        raise HTTPException(503, str(exc)) from exc
        return current_service

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/audits", response_model=AuditStatus)
    def submit(
        claim: str = Form(...), file: UploadFile = File(...), audit_service: AuditService = Depends(get_service)
    ) -> AuditStatus:
        if file.content_type != "application/pdf":
            raise HTTPException(422, "请上传 PDF 文件")
        try:
            fields = json.loads(claim)
            fields["invoice_file"] = file.filename or "上传发票.pdf"
            parsed = Claim.model_validate(fields)
        except (ValueError, TypeError, ValidationError) as exc:
            raise HTTPException(422, f"报销单格式无效：{exc}") from exc
        RUNTIME.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(suffix=".pdf", dir=RUNTIME, delete=False) as temp:
            temp_path = Path(temp.name)
            try:
                while chunk := file.file.read(1024 * 1024):
                    temp.write(chunk)
                temp.flush()
                return audit_service.submit(parsed, temp_path)
            finally:
                temp_path.unlink(missing_ok=True)

    @app.get("/audits", response_model=list[AuditStatus])
    def list_audits(
        status: Literal["pending_review", "done"] | None = None,
        employee: str | None = None,
        audit_service: AuditService = Depends(get_service),
    ) -> list[AuditStatus]:
        return audit_service.list_audits(status, employee)

    @app.get("/audits/{audit_id}", response_model=AuditStatus)
    def get_audit(audit_id: str, audit_service: AuditService = Depends(get_service)) -> AuditStatus:
        try:
            return audit_service.get(audit_id)
        except KeyError as exc:
            raise HTTPException(404, "审核记录不存在") from exc

    @app.post("/audits/{audit_id}/review", response_model=AuditStatus)
    def review(audit_id: str, body: ReviewInput, audit_service: AuditService = Depends(get_service)) -> AuditStatus:
        try:
            return audit_service.review(audit_id, body)
        except KeyError as exc:
            raise HTTPException(404, "审核记录不存在") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/audits/{audit_id}/corrections")
    def record_correction(
        audit_id: str, body: CorrectionInput, audit_service: AuditService = Depends(get_service)
    ) -> dict:
        try:
            return audit_service.record_correction(audit_id, body.reviewer, body.field, body.corrected_value)
        except KeyError as exc:
            raise HTTPException(404, "审核记录不存在") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/corrections")
    def list_corrections(audit_service: AuditService = Depends(get_service)) -> list[dict]:
        return audit_service.list_corrections()

    @app.post("/audits/{audit_id}/assistant", response_model=AssistantAnswer)
    def assistant(
        audit_id: str, body: AssistantQuestion, audit_service: AuditService = Depends(get_service)
    ) -> AssistantAnswer:
        try:
            audit = audit_service.get(audit_id)
        except KeyError as exc:
            raise HTTPException(404, "审核记录不存在") from exc
        return ask_assistant(audit_service, audit, body.question)

    return app


app = create_app()

"""报销审核 HTTP 接口。

输入报销单 JSON 和 PDF、复核意见，输出审核进度与报告。
"""

import json
import tempfile
import threading
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError

from app.assistant import AssistantAnswer, ask_assistant
from app.extraction.extract import UNAVAILABLE_MESSAGE, failure_message
from app.llm import create_client
from app.policy_rules import rules_for
from app.schemas import AuditStatus, Claim, ReviewInput
from app.service import AuditService


# ---------- 路径 ----------

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "data" / "runtime"
HISTORY = ROOT / "data" / "generated" / "reimbursed_history.json"
FILE_TYPES = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png"}
MAX_UPLOAD = 10 * 1024 * 1024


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
                        current_service = AuditService(create_client(), RUNTIME / "audit.db", HISTORY)
                    except ValueError as exc:
                        raise HTTPException(503, str(exc)) from exc
        return current_service

    def get_extract_service() -> AuditService | None:
        """配置故障在预识别接口返回可手填的业务提示。"""
        try:
            return get_service()
        except HTTPException as exc:
            if exc.status_code != 503:
                raise
            return None

    def save_temp(file: UploadFile) -> Path:
        """按 MIME 保存原始格式，并在读取时限制大小。"""
        suffix = FILE_TYPES.get(file.content_type or "")
        if suffix is None:
            raise HTTPException(422, "请上传 PDF、JPG 或 PNG 发票")
        RUNTIME.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(suffix=suffix, dir=RUNTIME, delete=False) as temp:
            path = Path(temp.name)
            size = 0
            try:
                while chunk := file.file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        raise HTTPException(413, "单个文件不能超过 10MB")
                    temp.write(chunk)
            except Exception:
                path.unlink(missing_ok=True)
                raise
        return path

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/audits", response_model=AuditStatus)
    def submit(
        claim: str = Form(...), file: UploadFile = File(...), audit_service: AuditService = Depends(get_service)
    ) -> AuditStatus:
        try:
            fields = json.loads(claim)
            fields["invoice_file"] = file.filename or "上传发票.pdf"
            parsed = Claim.model_validate(fields)
        except (ValueError, TypeError, ValidationError) as exc:
            raise HTTPException(422, f"报销单格式无效：{exc}") from exc
        try:
            rules_for(parsed.submit_date)
        except ValueError as exc:
            raise HTTPException(422, "提交日期早于报销制度生效日期，请核对") from exc
        temp_path = save_temp(file)
        try:
            return audit_service.submit(parsed, temp_path)
        finally:
            temp_path.unlink(missing_ok=True)

    @app.post("/invoices/extract")
    def extract(
        file: UploadFile = File(...), audit_service: AuditService | None = Depends(get_extract_service)
    ) -> dict:
        if audit_service is None:
            return {"invoice": None, "message": UNAVAILABLE_MESSAGE, "reason": "unavailable"}
        temp_path = save_temp(file)
        try:
            result = audit_service.extract(temp_path)
            reason, message = (
                failure_message(result)
                if result.invoice is None else (None, "发票字段已识别，请核对后提交。")
            )
            return {
                "invoice": result.invoice.model_dump(mode="json") if result.invoice else None,
                "message": message,
                "reason": reason,
            }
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

    @app.head("/audits/{audit_id}/invoice")
    @app.get("/audits/{audit_id}/invoice")
    def get_invoice(audit_id: str, audit_service: AuditService = Depends(get_service)) -> FileResponse:
        try:
            path = audit_service.invoice_path(audit_id)
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(404, "发票原件不存在") from exc
        media_type = {suffix: mime for mime, suffix in FILE_TYPES.items()}[path.suffix.lower()]
        return FileResponse(path, media_type=media_type)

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

    if (ROOT / "web" / "dist").is_dir():
        app.mount("/", StaticFiles(directory=ROOT / "web" / "dist", html=True), name="web")
    return app


app = create_app()

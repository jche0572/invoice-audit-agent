"""用 SQLite 保存成功的发票字段抽取结果。"""

import sqlite3
import threading
from pathlib import Path

from app.schemas import ExtractionResult


class ExtractionCache:
    """按 PDF 内容、模型和提示词查找已校验的抽取结果。"""

    def __init__(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        self.conn.execute("""CREATE TABLE IF NOT EXISTS extractions (
            pdf_hash TEXT NOT NULL, model TEXT NOT NULL, prompt_version TEXT NOT NULL,
            prompt_hash TEXT NOT NULL, result TEXT NOT NULL,
            PRIMARY KEY (pdf_hash, model, prompt_version, prompt_hash)
        )""")
        self.conn.commit()

    def get(self, pdf_hash: str, model: str, prompt_version: str, prompt_hash: str) -> ExtractionResult | None:
        with self.lock:
            row = self.conn.execute(
                "SELECT result FROM extractions WHERE pdf_hash=? AND model=? AND prompt_version=? AND prompt_hash=?",
                (pdf_hash, model, prompt_version, prompt_hash),
            ).fetchone()
        return ExtractionResult.model_validate_json(row[0]) if row else None

    def put(self, pdf_hash: str, model: str, prompt_version: str, prompt_hash: str,
            result: ExtractionResult) -> None:
        # 失败不复用，下次提交仍有机会重新识别。
        if result.invoice is None:
            return
        with self.lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO extractions VALUES (?, ?, ?, ?, ?)",
                (pdf_hash, model, prompt_version, prompt_hash, result.model_dump_json()),
            )
            self.conn.commit()

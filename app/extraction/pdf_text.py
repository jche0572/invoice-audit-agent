"""读取发票 PDF 中可复制的文字，供字段抽取使用。

输入 PDF 路径，返回所有页面的文本；扫描件等没有文字时返回空字符串。
"""

from pathlib import Path

import pdfplumber


# ---------- PDF 文本 ----------


def read_pdf_text(pdf_path: Path) -> str:
    """按页面顺序读取 PDF 文字，没有可读文字时返回空字符串。"""
    with pdfplumber.open(pdf_path) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages).strip()

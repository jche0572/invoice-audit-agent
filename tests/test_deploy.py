"""检查部署文件包含阶段 7 的关键配置。"""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_docker_build_generates_samples() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert "python -m data.generate" in dockerfile


def test_dockerignore_excludes_env() -> None:
    patterns = (ROOT / ".dockerignore").read_text().splitlines()
    assert ".env" in patterns


def test_compose_connects_ui_to_api() -> None:
    compose = (ROOT / "docker-compose.yml").read_text()
    assert "  api:" in compose
    assert "  ui:" in compose
    assert "API_URL: http://api:8000" in compose


def test_ci_runs_pytest() -> None:
    workflow = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "python -m pytest -q" in workflow

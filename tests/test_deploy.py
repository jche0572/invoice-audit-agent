"""检查部署文件包含阶段 7 的关键配置。"""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_docker_build_generates_samples() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert "FROM node:22-slim AS web" in dockerfile
    assert "RUN npm ci" in dockerfile
    assert "RUN npm run build" in dockerfile
    assert "COPY --from=web /web/dist /app/web/dist" in dockerfile
    assert "python -m data.generate" in dockerfile
    assert "useradd --create-home --uid 1000 app" in dockerfile
    assert 'CMD ["scripts/start.sh"]' in dockerfile


def test_dockerignore_excludes_env() -> None:
    patterns = (ROOT / ".dockerignore").read_text().splitlines()
    assert ".env" in patterns


def test_compose_connects_ui_to_api() -> None:
    compose = (ROOT / "docker-compose.yml").read_text()
    assert "  api:" in compose
    assert 'command: ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000"]' in compose
    assert "  ui:" in compose
    assert "API_URL: http://api:8000" in compose


def test_ci_runs_pytest() -> None:
    workflow = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "python -m pytest -q" in workflow


def test_readme_has_space_front_matter() -> None:
    readme = (ROOT / "README.md").read_text()
    assert readme.startswith("---\n")
    front_matter = readme.split("---\n", 2)[1]
    assert "sdk: docker" in front_matter
    assert "app_port: 8000" in front_matter
    description = next(line for line in front_matter.splitlines() if line.startswith("short_description: "))
    assert len(description.removeprefix("short_description: ")) <= 60


def test_single_container_uses_one_api_port() -> None:
    start = (ROOT / "scripts/start.sh").read_text()
    assert 'uvicorn app.api:app --host 0.0.0.0 --port "${PORT:-8000}"' in start


def test_hf_sync_uses_configured_token_and_space() -> None:
    workflow = (ROOT / ".github/workflows/sync-hf.yml").read_text()
    assert "secrets.HF_TOKEN" in workflow
    assert "vars.HF_SPACE" in workflow
    assert "https://hf:${HF_TOKEN}@huggingface.co/spaces/${HF_SPACE}" in workflow
    assert "hf_" not in workflow


def test_ui_employees_match_generator():
    """界面不能 import data（streamlit 的导入路径只有 ui/），名单要与生成器保持一致。"""
    import ast
    from pathlib import Path

    from data.generate import EMPLOYEES

    source = Path(__file__).resolve().parents[1] / "ui" / "app.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    imports = [node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    assert not any((module or "").startswith(("data", "app")) for module in imports)
    names = next(node.value for node in tree.body if isinstance(node, ast.Assign)
                 and getattr(node.targets[0], "id", "") == "EMPLOYEES")
    assert ast.literal_eval(names) == EMPLOYEES

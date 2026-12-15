"""构建并运行报销核对 LangGraph。

输入报销单、发票 PDF、客户端和查重历史，返回 AuditReport。
"""

from functools import partial
from pathlib import Path
from time import perf_counter

from pydantic import BaseModel

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.extraction.cache import ExtractionCache
from app.graph.nodes import (
    auto_decision_node,
    check_node,
    crosscheck_node,
    extract_node,
    human_review_node,
    judge_node,
    report_node,
    route_after_extract,
    route_after_judge,
)
from app.graph.state import AuditState
from app.llm import LLMClient
from app.schemas import AuditReport, Claim, StepTrace


class CountingClient:
    """只累计当前节点执行期间的模型调用与用量。"""

    def __init__(self, client: LLMClient) -> None:
        self.client = client
        self.model = getattr(client, "model", "unknown")
        self.cache_model = getattr(client, "cache_model", self.model)
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.wait_seconds = 0.0

    def generate_json(self, prompt: str, schema: type[BaseModel], pdf_bytes: bytes | None = None,
                      mime_type: str = "application/pdf") -> str:
        try:
            if mime_type == "application/pdf":
                result = self.client.generate_json(prompt, schema, pdf_bytes=pdf_bytes)
            else:
                result = self.client.generate_json(prompt, schema, pdf_bytes=pdf_bytes, mime_type=mime_type)
        finally:
            self.calls += getattr(self.client, "last_attempts", 1)
        usage = getattr(self.client, "last_usage", None)
        self.input_tokens += getattr(usage, "input_tokens", 0) or 0
        self.output_tokens += getattr(usage, "output_tokens", 0) or 0
        # 评测用的限速器会先等待再调用，这段时间不属于模型延迟。
        self.wait_seconds += getattr(self.client, "last_wait_seconds", 0) or 0
        return result


def traced_node(name: str, node, client: LLMClient | None = None):
    """节点成功返回才追加 trace；interrupt 的首次执行不会留下重复记录。"""
    def run(state: AuditState) -> dict[str, object]:
        counter = CountingClient(client) if client is not None else None
        started = perf_counter()
        update = node(state, client=counter) if counter is not None else node(state)
        step = StepTrace(
            step=name,
            seconds=perf_counter() - started - (counter.wait_seconds if counter else 0),
            llm_calls=counter.calls if counter else 0,
            input_tokens=counter.input_tokens if counter else 0,
            output_tokens=counter.output_tokens if counter else 0,
        )
        update["trace"] = [step]
        return update
    return run


# ---------- 图构建 ----------


def build_graph(
    client: LLMClient, checkpointer: BaseCheckpointSaver | None = None, pause_for_review: bool = False,
    prompt_version: str = "v1",
    cache: ExtractionCache | None = None,
    crosscheck_enabled: bool = True,
) -> CompiledStateGraph:
    """构建抽取、检查、说明、路由和报告的可执行图。"""
    if pause_for_review and checkpointer is None:
        raise ValueError("人工复核暂停需要 checkpointer")
    graph = StateGraph(AuditState)
    # client 固定到需要它的节点；每张报销单的历史记录仍通过 state 传入。
    graph.add_node("extract", traced_node("extract", partial(extract_node, prompt_version=prompt_version, cache=cache), client))
    graph.add_node("crosscheck", traced_node("crosscheck", partial(crosscheck_node, enabled=crosscheck_enabled), client))
    graph.add_node("check", traced_node("check", check_node))
    graph.add_node("judge", traced_node("judge", judge_node, client))
    graph.add_node("auto_decision", traced_node("auto_decision", auto_decision_node))
    graph.add_node("human_review", traced_node("human_review", partial(human_review_node, pause_for_review=pause_for_review)))
    graph.add_node("report", report_node)
    graph.add_edge(START, "extract")
    graph.add_conditional_edges("extract", route_after_extract, {"check": "crosscheck", "human_review": "human_review"})
    graph.add_edge("crosscheck", "check")
    graph.add_edge("check", "judge")
    graph.add_conditional_edges(
        "judge",
        route_after_judge,
        {"auto_decision": "auto_decision", "human_review": "human_review"},
    )
    graph.add_edge("auto_decision", "report")
    graph.add_edge("human_review", "report")
    graph.add_edge("report", END)
    return graph.compile(checkpointer=checkpointer)


# ---------- 对外入口 ----------


def audit_claim(claim: Claim, pdf_path: Path, client: LLMClient, history: dict[str, str],
                prompt_version: str = "v1") -> AuditReport:
    """对一张报销单运行完整图，返回最终报告。"""
    result = build_graph(client, prompt_version=prompt_version).invoke(
        {"claim": claim, "pdf_path": pdf_path, "history": history})
    return result["report"]

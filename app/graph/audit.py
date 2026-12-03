"""构建并运行报销核对 LangGraph。

输入报销单、发票 PDF、客户端和查重历史，返回 AuditReport。
"""

from functools import partial
from pathlib import Path

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.graph.nodes import (
    auto_decision_node,
    check_node,
    extract_node,
    human_review_node,
    judge_node,
    report_node,
    route_after_extract,
    route_after_judge,
)
from app.graph.state import AuditState
from app.llm import LLMClient
from app.schemas import AuditReport, Claim


# ---------- 图构建 ----------


def build_graph(
    client: LLMClient, checkpointer: BaseCheckpointSaver | None = None, pause_for_review: bool = False,
    prompt_version: str = "v1",
) -> CompiledStateGraph:
    """构建抽取、检查、说明、路由和报告的可执行图。"""
    if pause_for_review and checkpointer is None:
        raise ValueError("人工复核暂停需要 checkpointer")
    graph = StateGraph(AuditState)
    # client 固定到需要它的节点；每张报销单的历史记录仍通过 state 传入。
    graph.add_node("extract", partial(extract_node, client=client, prompt_version=prompt_version))
    graph.add_node("check", check_node)
    graph.add_node("judge", partial(judge_node, client=client))
    graph.add_node("auto_decision", auto_decision_node)
    graph.add_node("human_review", partial(human_review_node, pause_for_review=pause_for_review))
    graph.add_node("report", report_node)
    graph.add_edge(START, "extract")
    graph.add_conditional_edges("extract", route_after_extract, {"check": "check", "human_review": "human_review"})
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

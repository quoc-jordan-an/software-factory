"""LangGraph wiring for the factory workflow."""

from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from software_factory.workflow.nodes import WorkflowNodes
from software_factory.workflow.runtime import Runtime
from software_factory.workflow.state import FactoryState

_NODES = (
    "initialize",
    "inspect",
    "plan",
    "plan_gate",
    "develop",
    "test",
    "review",
    "commit",
    "push",
    "pull_request",
    "merge_gate",
    "finalize",
    "halt",
)


def build_graph(runtime: Runtime):
    nodes = WorkflowNodes(runtime)
    graph = StateGraph(FactoryState)
    graph.add_node("router", nodes.router)
    for name in _NODES:
        graph.add_node(name, getattr(nodes, name))
    graph.add_edge(START, "router")
    graph.add_conditional_edges("router", _route_entry, {name: name for name in _NODES})
    _branch(graph, "initialize", {"inspect", "halt"})
    _branch(graph, "inspect", {"plan", "halt"})
    _branch(graph, "plan", {"plan_gate", "halt"})
    _branch(graph, "plan_gate", {"develop", "halt", "wait"})
    _branch(graph, "develop", {"test", "halt"})
    _branch(graph, "test", {"review", "halt"})
    _branch(graph, "review", {"develop", "commit", "halt"})
    _branch(graph, "commit", {"push", "pull_request", "merge_gate", "finalize", "halt"})
    _branch(graph, "push", {"pull_request", "merge_gate", "finalize", "halt"})
    _branch(graph, "pull_request", {"merge_gate", "finalize", "halt"})
    _branch(graph, "merge_gate", {"finalize", "halt", "wait"})
    graph.add_edge("finalize", END)
    graph.add_edge("halt", END)
    return graph.compile()


def _branch(graph: StateGraph, source: str, actions: set[str]) -> None:
    mapping = {action: END if action == "wait" else action for action in actions}
    graph.add_conditional_edges(source, _route_next(actions), mapping)


def _route_entry(state: FactoryState) -> str:
    node = state.get("resume_node") or "initialize"
    if node not in _NODES:
        return "halt"
    return node


def _route_next(allowed: set[str]):
    def route(state: FactoryState) -> str:
        action = state.get("next_action")
        if action in allowed:
            return action
        return "halt" if "halt" in allowed else next(iter(allowed))

    return route

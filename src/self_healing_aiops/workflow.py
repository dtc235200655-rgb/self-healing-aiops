from pathlib import Path
from typing import Any, Callable

from langgraph.graph import END, StateGraph

from .agents import diagnose_with_ollama, recommend_action
from .guardian import verify
from .ml import load_model, predict_context
from .policy import dry_run, load_policy
from .schemas import WorkflowState


def build_workflow(
    model_path: str | Path,
    policy_path: str | Path,
    audit_path: str | Path = "data/audit.jsonl",
    ollama_model: str = "qwen2.5:3b-instruct",
    ollama_url: str = "http://localhost:11434",
    diagnosis_function: Callable[..., dict[str, Any]] = diagnose_with_ollama,
):
    artifact = load_model(model_path)
    policy = load_policy(policy_path)

    def detect(state: WorkflowState) -> dict[str, Any]:
        request = state["request"]
        context = predict_context(
            artifact,
            request["telemetry"],
            request["timestamp"],
            request.get("history", []),
        )
        return {"context": context}

    def diagnose(state: WorkflowState) -> dict[str, Any]:
        request = state["request"]
        diagnosis = diagnosis_function(
            state["context"],
            request.get("evidence", []),
            ollama_model,
            ollama_url,
            state.get("feedback", ""),
        )
        return {"diagnosis": diagnosis}

    def recommend(state: WorkflowState) -> dict[str, Any]:
        return {
            "action": recommend_action(state["context"]["label"], policy)
        }

    def guardian(state: WorkflowState) -> dict[str, Any]:
        result = verify(
            state["context"],
            state["diagnosis"],
            state["action"],
            state["request"].get("evidence", []),
            policy,
        )
        retry_count = state.get("retry_count", 0)
        if not result["passed"] and retry_count < 1:
            return {
                "guardian": result,
                "retry_count": retry_count + 1,
                "retry_requested": True,
                "feedback": "; ".join(result["issues"]),
            }
        return {
            "guardian": result,
            "retry_count": retry_count,
            "retry_requested": False,
        }

    def policy_check(state: WorkflowState) -> dict[str, Any]:
        decision = dry_run(
            policy,
            state["context"]["label"],
            state["action"]["id"],
            audit_path,
        )
        return {"decision": decision}

    def blocked(state: WorkflowState) -> dict[str, Any]:
        decision = {
            "approved": False,
            "execution": "dry_run",
            "executed": False,
            "reason": "Guardian rejected the diagnosis after one retry.",
            "guardian_issues": state["guardian"]["issues"],
        }
        return {"decision": decision}

    def route_after_guardian(state: WorkflowState) -> str:
        if state["guardian"]["passed"]:
            return "policy"
        if state.get("retry_requested", False):
            return "retry"
        return "blocked"

    graph = StateGraph(WorkflowState)
    graph.add_node("detect", detect)
    graph.add_node("diagnose", diagnose)
    graph.add_node("recommend", recommend)
    graph.add_node("guardian", guardian)
    graph.add_node("policy", policy_check)
    graph.add_node("blocked", blocked)
    graph.set_entry_point("detect")
    graph.add_edge("detect", "diagnose")
    graph.add_edge("diagnose", "recommend")
    graph.add_edge("recommend", "guardian")
    graph.add_conditional_edges(
        "guardian",
        route_after_guardian,
        {"retry": "diagnose", "policy": "policy", "blocked": "blocked"},
    )
    graph.add_edge("policy", END)
    graph.add_edge("blocked", END)
    return graph.compile()

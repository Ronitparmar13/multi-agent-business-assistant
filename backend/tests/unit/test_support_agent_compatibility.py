from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SUPPORT_SRC = REPO_ROOT / "backend" / "app" / "agents" / "support_agent" / "src"

REQUIRED_SUPPORT_FILES = [
    "state.py",
    "llm.py",
    "routing.py",
    "retriever.py",
    "ingestion.py",
    "nodes.py",
    "graph.py",
    "test_agent.py",
]


def test_support_rag_files_are_present_and_unmoved() -> None:
    for name in REQUIRED_SUPPORT_FILES:
        path = SUPPORT_SRC / name
        assert path.is_file(), f"missing Support RAG file: {path}"


def test_support_generate_response_signature_unchanged() -> None:
    tree = ast.parse((SUPPORT_SRC / "llm.py").read_text(encoding="utf-8"))
    functions = [
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "generate_response"
    ]
    assert len(functions) == 1
    args = [arg.arg for arg in functions[0].args.args]
    assert args == ["messages"]


def test_support_run_agent_signature_unchanged() -> None:
    tree = ast.parse((SUPPORT_SRC / "test_agent.py").read_text(encoding="utf-8"))
    functions = [
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "run_agent"
    ]
    assert len(functions) == 1
    args = [arg.arg for arg in functions[0].args.args]
    assert args == ["query"]
    assert functions[0].decorator_list == []


def test_support_state_class_still_defined() -> None:
    tree = ast.parse((SUPPORT_SRC / "state.py").read_text(encoding="utf-8"))
    class_names = [
        node.name for node in tree.body if isinstance(node, ast.ClassDef)
    ]
    assert "SupportState" in class_names

"""Optional LangChain-backed package summaries and risk interpretation."""

from __future__ import annotations

import json
import os
from typing import Any

from .models import Inventory


def add_llm_interpretations(inventory: Inventory) -> None:
    """Enrich package rows using the configured LangChain chat model."""
    model_name = os.getenv("SSIS_LLM_MODEL", "openai:gpt-4o-mini")
    try:
        from langchain.chat_models import init_chat_model
    except ImportError as exc:
        raise RuntimeError(
            "LLM summaries require the optional packages: pip install langchain langchain-openai"
        ) from exc

    try:
        model = init_chat_model(model_name)
        for package in inventory.packages:
            package_name = package["Package"]
            package_tasks = [
                row for row in inventory.tasks if row.get("Package") == package_name
            ]
            package_components = [
                row for row in inventory.components if row.get("Package") == package_name
            ]
            package_logic = [
                row for row in inventory.transformations if row.get("Package") == package_name
            ]
            package_sql = [row for row in inventory.sql if row.get("Package") == package_name]
            evidence: dict[str, Any] = {
                "tasks": package_tasks,
                "components": package_components,
                "logic": package_logic,
                "sql": package_sql,
            }
            response = model.invoke(
                "Summarize this SSIS package's transformations in plain language and "
                "identify only evidence-supported risks among hardcoded values, "
                "unparameterized SQL, and missing error outputs. Never invent details. "
                "Return JSON with keys summary and risks (an array of strings).\n"
                + json.dumps(evidence, ensure_ascii=True, default=str)[:24000]
            )
            content = getattr(response, "content", str(response))
            try:
                interpretation = json.loads(content)
            except (json.JSONDecodeError, TypeError):
                interpretation = {"summary": str(content), "risks": []}
            package["Transformation summary"] = str(interpretation.get("summary", ""))
            risks = interpretation.get("risks", [])
            package["Risk flags"] = (
                "; ".join(map(str, risks)) if isinstance(risks, list) else str(risks)
            )
    except Exception as exc:
        raise RuntimeError(f"LangChain model {model_name!r} could not summarize packages: {exc}") from exc

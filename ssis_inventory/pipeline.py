"""End-to-end orchestration kept separate from CLI and UI concerns."""

from __future__ import annotations

from pathlib import Path

from .database import resolve_procedures
from .excel import timestamped_output, write_workbook
from .models import Inventory
from .parser import parse_solution
from .llm import add_llm_interpretations
from .sql_file import add_sql_file


def run_pipeline(
    input_path: str | Path,
    output_path: str | Path | None = None,
    database_connection: str | None = None,
    use_llm: bool = False,
    sql_files: list[str | Path] | None = None,
) -> tuple[Path, Inventory]:
    """Parse, optionally enrich, and export an SSIS solution inventory."""
    inventory = parse_solution(input_path)
    for sql_file in sql_files or []:
        add_sql_file(inventory, sql_file)
    unresolved = resolve_procedures(inventory, database_connection)
    if unresolved and not database_connection:
        inventory.warnings.append(
            "Stored procedures not resolved (no database connection): "
            + ", ".join(unresolved)
        )
    if use_llm:
        try:
            add_llm_interpretations(inventory)
        except (RuntimeError, ValueError, OSError) as exc:
            inventory.warnings.append(f"LLM interpretation unavailable: {exc}")
    for package in inventory.packages:
        package["Warnings"] = "; ".join(inventory.warnings)
    destination = Path(output_path) if output_path else timestamped_output()
    return write_workbook(inventory, destination), inventory

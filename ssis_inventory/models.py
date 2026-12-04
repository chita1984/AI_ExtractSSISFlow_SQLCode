"""Shared data structures for SSIS inventory results."""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Inventory:
    """Normalized workbook data plus package-level metadata."""

    packages: list[dict[str, Any]] = field(default_factory=list)
    tasks: list[dict[str, Any]] = field(default_factory=list)
    control_flow: list[dict[str, Any]] = field(default_factory=list)
    components: list[dict[str, Any]] = field(default_factory=list)
    data_flow: list[dict[str, Any]] = field(default_factory=list)
    mappings: list[dict[str, Any]] = field(default_factory=list)
    transformations: list[dict[str, Any]] = field(default_factory=list)
    sql: list[dict[str, Any]] = field(default_factory=list)
    connections: list[dict[str, Any]] = field(default_factory=list)
    variables: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def tables(self) -> dict[str, list[dict[str, Any]]]:
        """Return the workbook's sheets in their documented order."""
        return {
            "Tasks": self.tasks,
            "Control Flow": self.control_flow,
            "Execution order": [
                {
                    **row,
                    "Step": row.get("Task", ""),
                    "Task type": row.get("Type", ""),
                }
                for row in self.tasks
            ],
            "Column Mappings": self.mappings,
            "Transformation Logic": self.transformations,
            "SQL and Procedures": self.sql,
            "Connections": self.connections,
            "Variables-Parameters": self.variables,
            "Warnings": [{"Warning": warning} for warning in self.warnings],
        }

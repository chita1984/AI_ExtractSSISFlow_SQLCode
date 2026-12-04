"""Optional SQL Server stored procedure resolution."""

from __future__ import annotations

import re
from typing import Any

from .models import Inventory

_PROC_PATTERN = re.compile(
    r"""(?ix)
    \b(?:EXEC(?:UTE)?\s+)
    (?:\[?(?P<schema>[A-Za-z_][\w$#]*)\]?\s*\.\s*)?
    \[?(?P<name>[A-Za-z_][\w$#]*)\]?
    """
)


def _procedure_names(statement: str) -> set[tuple[str, str]]:
    names = set()
    for match in _PROC_PATTERN.finditer(statement):
        name = match.group("name")
        if name.lower() not in {"sp_executesql", "openquery", "openrowset"}:
            names.add((match.group("schema") or "dbo", name))
    return names


def resolve_procedures(
    inventory: Inventory, connection_string: str | None
) -> list[str]:
    """Add procedure definitions to the SQL sheet when a connection is supplied."""
    references: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in inventory.sql:
        if row.get("Kind") == "SQL file definition" or str(
            row.get("Resolution", "")
        ).startswith("Resolved from provided SQL file:"):
            continue
        for schema, name in _procedure_names(row.get("SQL / Procedure", "")):
            references.setdefault((schema, name), []).append(row)

    if not references:
        return []

    if not connection_string:
        for (schema, name), rows in references.items():
            for row in rows:
                row["Resolution"] = f"Not resolved (no database connection): {schema}.{name}"
        return [f"{schema}.{name}" for schema, name in sorted(references)]

    try:
        import pyodbc
    except ImportError:
        message = "pyodbc is not installed; stored procedures were not resolved."
        inventory.warnings.append(message)
        for (schema, name), rows in references.items():
            for row in rows:
                row["Resolution"] = f"Not resolved (pyodbc unavailable): {schema}.{name}"
        return [f"{schema}.{name}" for schema, name in sorted(references)]

    unresolved: list[str] = []
    try:
        with pyodbc.connect(connection_string, timeout=10) as connection:
            cursor = connection.cursor()
            for (schema, name), rows in references.items():
                cursor.execute(
                    """
                    SELECT sm.definition
                    FROM sys.sql_modules AS sm
                    JOIN sys.objects AS o ON o.object_id = sm.object_id
                    JOIN sys.schemas AS s ON s.schema_id = o.schema_id
                    WHERE s.name = ? AND o.name = ? AND o.type = 'P'
                    """,
                    schema,
                    name,
                )
                result = cursor.fetchone()
                if result and result[0]:
                    definition = result[0]
                    inventory.sql.append(
                        {
                            **{key: rows[0].get(key, "") for key in ("Package", "Project", "Source file")},
                            "Kind": "Stored procedure definition",
                            "Object": f"{schema}.{name}",
                            "SQL / Procedure": definition,
                            "Resolution": "Resolved from SQL Server",
                        }
                    )
                    for row in rows:
                        row["Resolution"] = f"Procedure found: {schema}.{name}"
                else:
                    unresolved.append(f"{schema}.{name}")
                    for row in rows:
                        row["Resolution"] = f"Not found in database: {schema}.{name}"
    except pyodbc.Error as exc:
        message = f"Database procedure lookup failed: {exc}"
        inventory.warnings.append(message)
        unresolved = [f"{schema}.{name}" for schema, name in sorted(references)]
        for (schema, name), rows in references.items():
            for row in rows:
                row["Resolution"] = f"Not resolved (database error): {schema}.{name}"
    return unresolved

"""Extract definitions and readable logic summaries from optional SQL files."""

from __future__ import annotations

import re
from pathlib import Path

from .models import Inventory

_OBJECT_PATTERN = re.compile(
    r"(?im)^\s*CREATE\s+(?:OR\s+ALTER\s+)?"
    r"(?P<kind>PROCEDURE|PROC|FUNCTION|VIEW|TRIGGER)\s+"
    r"(?P<name>(?:\[[^\]]+\]|[\w#$]+)(?:\s*\.\s*(?:\[[^\]]+\]|[\w#$]+))?)"
)
_EXEC_PATTERN = re.compile(
    r"(?ix)\b(?:EXEC(?:UTE)?\s+)"
    r"(?:\[?(?P<schema>[A-Za-z_][\w$#]*)\]?\s*\.\s*)?"
    r"\[?(?P<name>[A-Za-z_][\w$#]*)\]?"
)
_LOGIC_PATTERN = re.compile(
    r"(?i)\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM|MERGE|SELECT|JOIN|WHERE|"
    r"GROUP\s+BY|HAVING|ORDER\s+BY|CASE|WHEN)\b"
)


def _normalize_name(name: str) -> tuple[str, str]:
    parts = [part.strip().strip("[]").casefold() for part in name.split(".")]
    if len(parts) == 1:
        return "dbo", parts[0]
    return parts[-2], parts[-1]


def _package_references(inventory: Inventory) -> dict[tuple[str, str], list[dict[str, str]]]:
    references: dict[tuple[str, str], list[dict[str, str]]] = {}
    for row in inventory.sql:
        for match in _EXEC_PATTERN.finditer(row.get("SQL / Procedure", "")):
            name = match.group("name")
            if name.casefold() in {"sp_executesql", "openquery", "openrowset"}:
                continue
            references.setdefault(
                ((match.group("schema") or "dbo").casefold(), name.casefold()), []
            ).append(row)
    return references


def _logic_rows(code: str, package_ref: dict[str, str], object_name: str) -> list[dict[str, str]]:
    logic_rows: list[dict[str, str]] = []
    for statement in (part.strip() for part in code.split(";")):
        if not statement:
            continue
        categories = list(dict.fromkeys(match.group(1).upper() for match in _LOGIC_PATTERN.finditer(statement)))
        if not categories:
            categories = ["SQL statement"]
        for category in categories:
            logic_rows.append(
                {
                    **package_ref,
                    "Component": object_name,
                    "Logic type": f"SQL {category}",
                    "Name": object_name,
                    "Expression": statement,
                    "Details": "Extracted from provided SQL file",
                }
            )
    return logic_rows


def add_sql_file(inventory: Inventory, sql_path: str | Path) -> None:
    """Append SQL objects and logic rows; report unreadable files as inventory gaps."""
    path = Path(sql_path).expanduser().resolve()
    try:
        content = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        try:
            content = path.read_text(encoding="cp1252")
        except (OSError, UnicodeDecodeError) as exc:
            inventory.warnings.append(f"Could not decode SQL file {path}: {exc}")
            return
    except OSError as exc:
        inventory.warnings.append(f"Could not read SQL file {path}: {exc}")
        return

    objects = list(_OBJECT_PATTERN.finditer(content))
    if objects:
        definitions = [
            (
                match,
                content[match.start() : objects[index + 1].start() if index + 1 < len(objects) else len(content)].strip(),
            )
            for index, match in enumerate(objects)
        ]
    else:
        definitions = [(None, content.strip())]

    references = _package_references(inventory)
    project = path.parent.name or path.stem
    for match, code in definitions:
        kind = match.group("kind").upper() if match else "SQL script"
        object_name = match.group("name") if match else path.name
        normalized_name = _normalize_name(object_name) if match else ("", "")
        package_rows: list[dict[str, str]] = []
        if kind in {"PROCEDURE", "PROC"}:
            package_rows = references.get(normalized_name, [])
        if package_rows:
            package_refs = [
                {
                    "Package": row.get("Package", ""),
                    "Project": row.get("Project", ""),
                    "Source file": str(path),
                }
                for row in package_rows
            ]
            for row in package_rows:
                row["Resolution"] = f"Resolved from provided SQL file: {object_name}"
        else:
            package_refs = [
                {"Package": "SQL Script", "Project": project, "Source file": str(path)}
            ]

        for package_ref in package_refs:
            inventory.sql.append(
                {
                    **package_ref,
                    "Kind": "SQL file definition" if match else "SQL file script",
                    "Object": object_name,
                    "SQL / Procedure": code,
                    "Resolution": (
                        "Definition extracted from provided SQL file"
                        if match
                        else "Script extracted from provided SQL file"
                    ),
                }
            )
            inventory.transformations.extend(_logic_rows(code, package_ref, object_name))

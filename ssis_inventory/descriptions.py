"""Plain-English explanations for extracted SQL and SSIS expressions."""

from __future__ import annotations

import re
from typing import Any


_OBJECT_PATTERN = re.compile(
    r"(?i)\bCREATE\s+(?:OR\s+ALTER\s+)?"
    r"(?P<kind>PROCEDURE|PROC|FUNCTION|VIEW|TRIGGER)\s+"
    r"(?P<name>(?:\[[^\]]+\]|[\w#$]+)(?:\s*\.\s*(?:\[[^\]]+\]|[\w#$]+))?)"
)
_EXEC_PATTERN = re.compile(
    r"(?i)\bEXEC(?:UTE)?\s+"
    r"((?:\[[^\]]+\]|[\w#$]+)(?:\s*\.\s*(?:\[[^\]]+\]|[\w#$]+))?)"
)
_IDENTIFIER = r"(?:\[[^\]]+\]|[\w#$@]+)"
_QUALIFIED_NAME = rf"{_IDENTIFIER}(?:\s*\.\s*{_IDENTIFIER}){{0,2}}"
_TABLE_REFERENCE_PATTERN = re.compile(
    rf"\b(?P<kind>FROM|JOIN|USING)\s+(?!\()"
    rf"(?P<name>{_QUALIFIED_NAME})"
    rf"(?:\s+(?:AS\s+)?(?P<alias>{_IDENTIFIER}))?",
    re.IGNORECASE,
)
_INSERT_PATTERN = re.compile(
    rf"\bINSERT\s+(?:INTO\s+)?(?P<target>{_QUALIFIED_NAME})", re.IGNORECASE
)
_SELECT_INTO_PATTERN = re.compile(
    rf"\bSELECT\b[\s\S]*?\bINTO\s+(?P<target>{_QUALIFIED_NAME})",
    re.IGNORECASE,
)
_UPDATE_PATTERN = re.compile(
    rf"\bUPDATE\s+(?P<target>{_QUALIFIED_NAME})"
    rf"(?:\s+(?:AS\s+)?(?P<alias>{_IDENTIFIER}))?\s+\bSET\b",
    re.IGNORECASE,
)
_DELETE_PATTERN = re.compile(
    rf"\bDELETE\s+(?:FROM\s+)?(?P<target>{_QUALIFIED_NAME})"
    rf"(?:\s+(?:AS\s+)?(?P<alias>{_IDENTIFIER}))?"
    rf"(?=\s+(?:FROM|WHERE|USING|;|$)|$)",
    re.IGNORECASE,
)
_MERGE_PATTERN = re.compile(
    rf"\bMERGE\s+(?:INTO\s+)?(?P<target>{_QUALIFIED_NAME})", re.IGNORECASE
)
_CTE_PATTERN = re.compile(
    rf"(?:\bWITH\b|,)\s*(?P<name>{_IDENTIFIER})\s+\bAS\s*\(",
    re.IGNORECASE,
)
_SQL_KEYWORDS = {
    "as", "cross", "full", "group", "having", "inner", "join", "left",
    "nolock", "on", "option", "order", "outer", "right", "set", "union",
    "where", "with",
}


def _clean_name(name: str) -> str:
    return ".".join(
        part.strip().strip("[]").strip()
        for part in re.split(r"\s*\.\s*", name.strip())
    )


def _unique_names(names: list[str]) -> list[str]:
    unique: dict[str, str] = {}
    for name in names:
        unique.setdefault(name.casefold(), name)
    return list(unique.values())


def _format_names(names: list[str]) -> str:
    formatted = [f"`{name}`" for name in _unique_names(names)]
    if len(formatted) < 2:
        return "".join(formatted)
    return f"{', '.join(formatted[:-1])} and {formatted[-1]}"


def _table_references(sql_text: str) -> tuple[list[tuple[str, str]], dict[str, str]]:
    ctes = {
        _clean_name(match.group("name")).casefold()
        for match in _CTE_PATTERN.finditer(sql_text)
    }
    references: list[tuple[str, str]] = []
    aliases: dict[str, str] = {}
    for match in _TABLE_REFERENCE_PATTERN.finditer(sql_text):
        name = _clean_name(match.group("name"))
        if name.casefold() not in ctes:
            references.append((match.group("kind").upper(), name))
        alias = match.group("alias")
        if alias and alias.casefold() not in _SQL_KEYWORDS:
            aliases[_clean_name(alias).casefold()] = name
    return references, aliases


def _resolved_target(raw_target: str, alias: str | None, aliases: dict[str, str]) -> str:
    target = _clean_name(raw_target)
    target_alias = _clean_name(alias).casefold() if alias else target.casefold()
    return aliases.get(target_alias, target)


def describe_sql(sql_text: str) -> str:
    """Summarize common SQL operations without calling an external model."""
    if not sql_text.strip():
        return "No SQL text was available to describe."

    sql_text = re.sub(r"/\*.*?\*/|--[^\r\n]*", " ", sql_text, flags=re.DOTALL)
    lowered = sql_text.casefold()
    descriptions: list[str] = []
    object_match = _OBJECT_PATTERN.search(sql_text)
    if object_match:
        object_name = _clean_name(object_match.group("name"))
        descriptions.append(f"Defines database object `{object_name}`.")

    exec_match = _EXEC_PATTERN.search(sql_text)
    if exec_match:
        procedure_name = _clean_name(exec_match.group(1))
        descriptions.append(f"Calls `{procedure_name}` to run its database logic.")

    has_table_activity = False
    for statement in sql_text.split(";"):
        references, aliases = _table_references(statement)
        table_names = _unique_names([name for _, name in references])
        merge_match = _MERGE_PATTERN.search(statement)
        insert_match = _INSERT_PATTERN.search(statement)
        select_into_match = _SELECT_INTO_PATTERN.search(statement)
        update_match = _UPDATE_PATTERN.search(statement)
        delete_match = _DELETE_PATTERN.search(statement)

        if merge_match:
            target = _clean_name(merge_match.group("target"))
            merge_sources = _unique_names(
                [name for kind, name in references if kind == "USING"]
            )
            if not merge_sources:
                merge_sources = [name for name in table_names if name.casefold() != target.casefold()]
            if merge_sources:
                descriptions.append(
                    f"Synchronizes data from {_format_names(merge_sources)} "
                    f"into `{target}`."
                )
            else:
                descriptions.append(f"Synchronizes rows in `{target}` with a source.")
            has_table_activity = True
        elif insert_match:
            target = _clean_name(insert_match.group("target"))
            sources = [name for name in table_names if name.casefold() != target.casefold()]
            if sources:
                descriptions.append(
                    f"Moves rows from {_format_names(sources)} into `{target}`."
                )
            else:
                descriptions.append(f"Adds rows to `{target}`.")
            has_table_activity = True
        elif select_into_match:
            target = _clean_name(select_into_match.group("target"))
            sources = [name for name in table_names if name.casefold() != target.casefold()]
            if sources:
                descriptions.append(
                    f"Creates `{target}` using data from {_format_names(sources)}."
                )
            else:
                descriptions.append(f"Creates `{target}` from the query results.")
            has_table_activity = True
        elif update_match:
            target = _resolved_target(
                update_match.group("target"), update_match.group("alias"), aliases
            )
            sources = [name for name in table_names if name.casefold() != target.casefold()]
            if sources:
                descriptions.append(
                    f"Updates `{target}` using matching data from {_format_names(sources)}."
                )
            else:
                descriptions.append(f"Updates rows in `{target}`.")
            has_table_activity = True
        elif delete_match:
            target = _resolved_target(
                delete_match.group("target"), delete_match.group("alias"), aliases
            )
            sources = [name for name in table_names if name.casefold() != target.casefold()]
            if sources:
                descriptions.append(
                    f"Removes matching rows from `{target}` using data from "
                    f"{_format_names(sources)}."
                )
            else:
                descriptions.append(f"Removes rows from `{target}`.")
            has_table_activity = True
        elif re.search(r"\bselect\b", statement, re.IGNORECASE):
            if table_names:
                descriptions.append(f"Reads data from {_format_names(table_names)}.")
            else:
                descriptions.append(
                    "Returns query results, but no source table is named in this SQL text."
                )

    if exec_match and not has_table_activity and not _TABLE_REFERENCE_PATTERN.search(sql_text):
        descriptions.append(
            "The called procedure's internal source and destination tables are not shown "
            "in this SQL text."
        )
    if re.search(r"\bjoin\b", lowered):
        descriptions.append("Combines related rows from the joined tables.")
    if re.search(r"\bwhere\b", lowered):
        descriptions.append("Filters rows using the conditions in the WHERE clause.")
    if re.search(r"\bgroup\s+by\b", lowered):
        descriptions.append("Groups rows, commonly to calculate totals or other aggregates.")
    if re.search(r"\border\s+by\b", lowered):
        descriptions.append("Sorts the resulting rows.")
    if re.search(r"\bcase\b", lowered):
        descriptions.append("Chooses a result based on conditional rules.")
    if not descriptions:
        descriptions.append(
            "Contains SQL code; no source or destination table could be identified."
        )
    return " ".join(dict.fromkeys(descriptions))


def describe_transformation(row: dict[str, Any]) -> str:
    """Explain a deterministic SSIS transformation/expression row."""
    logic_type = str(row.get("Logic type", "")).casefold()
    name = str(row.get("Name") or row.get("Component") or "this step")
    expression = str(row.get("Expression", "")).strip()
    details = str(row.get("Details", "")).strip()

    if "derived" in logic_type:
        if expression:
            return f"Calculates output `{name}` using this formula: {expression}"
        return f"Creates or updates output `{name}` using a derived-column formula."
    if "lookup" in logic_type:
        return (
            f"Looks up matching reference data for `{name}`."
            + (f" The configured logic is: {expression}" if expression else "")
        )
    if "conditional" in logic_type or "split" in logic_type or "condition" in logic_type:
        return (
            f"Checks a condition to decide how `{name}` routes data."
            + (f" Condition: {expression}" if expression else "")
        )
    if "join" in logic_type or "merge" in logic_type:
        return (
            f"Combines input data in `{name}`."
            + (f" The configured logic is: {expression}" if expression else "")
        )
    if expression and re.search(
        r"\b(select|insert|update|delete|merge|exec(?:ute)?)\b",
        expression,
        re.IGNORECASE,
    ):
        return describe_sql(expression)
    if expression:
        return f"Applies this expression in `{name}`: {expression}"
    if details:
        return f"Uses the `{row.get('Logic type', 'transformation')}` setting: {details}"
    return f"Applies the `{row.get('Logic type', 'transformation')}` logic in `{name}`."

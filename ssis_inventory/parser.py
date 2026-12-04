"""Deterministic extraction of SSIS metadata from DTSX and ISPAC files."""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path
from typing import Any, Iterable
from xml.etree import ElementTree as ET

from .models import Inventory

def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].split(":")[-1]


def _attribute(element: ET.Element, name: str, default: str = "") -> str:
    for key, value in element.attrib.items():
        if _local_name(key) == name:
            return value
    return default


def _descendants(element: ET.Element, name: str) -> Iterable[ET.Element]:
    return (node for node in element.iter() if _local_name(node.tag) == name)


def _children(element: ET.Element, name: str) -> Iterable[ET.Element]:
    return (node for node in element if _local_name(node.tag) == name)


def _property_values(element: ET.Element) -> dict[str, str]:
    values: dict[str, str] = {}
    for prop in element.iter():
        if _local_name(prop.tag).lower() != "property":
            continue
        prop_name = _attribute(prop, "Name", _attribute(prop, "name"))
        if prop_name:
            values[prop_name] = prop.text or ""
    return values


def _package_name(root: ET.Element, fallback: str) -> str:
    for node in root.iter():
        if _local_name(node.tag) in ("Executable", "DTS:Executable", "Object"):
            name = _attribute(node, "ObjectName")
            if name:
                return name
    return fallback


def _project_name(path: Path, solution_root: Path, ispac_project: str = "") -> str:
    if ispac_project:
        return ispac_project
    for parent in (path.parent, *path.parents):
        project_files = sorted(parent.glob("*.dtproj"))
        if project_files:
            return project_files[0].stem
        if parent == solution_root:
            break
    return path.parent.name or solution_root.name


def _task_type(task: ET.Element) -> str:
    creation_name = _attribute(task, "CreationName")
    if creation_name:
        return creation_name
    for key, value in task.attrib.items():
        if _local_name(key) == "ExecutableType":
            return value
    return _local_name(task.tag)


def _sql_text(task: ET.Element) -> list[tuple[str, str]]:
    statements: list[tuple[str, str]] = []
    for node in task.iter():
        local = _local_name(node.tag)
        name = _attribute(node, "Name", _attribute(node, "name"))
        if local.lower() == "property" and name and (
            "sqlstatement" in name.lower()
            or name.lower() in {"sqlcommand", "storedprocedure"}
        ):
            text = (node.text or "").strip()
            if text:
                statements.append((name, text))
    return statements


def _precedence(root: ET.Element) -> list[str]:
    constraints = []
    for node in _descendants(root, "PrecedenceConstraint"):
        fields = [
            f"{key}={value}"
            for key in ("From", "To", "EvalOp", "Value", "Expression")
            if (value := _attribute(node, key))
        ]
        if fields:
            constraints.append(" | ".join(fields))
    return constraints


def _control_flow_edges(
    package_ref: dict[str, str], root: ET.Element, tasks: list[ET.Element]
) -> list[dict[str, str]]:
    aliases: dict[str, str] = {}
    for task in tasks:
        name = _attribute(task, "ObjectName", _attribute(task, "Name"))
        if not name:
            continue
        for alias in (
            name,
            _attribute(task, "DTSID"),
            _attribute(task, "ID"),
            _attribute(task, "refId"),
        ):
            if alias:
                aliases[alias.casefold()] = name

    def resolve_task(reference: str) -> str:
        reference = reference.strip()
        candidates = [reference, reference.rsplit("\\", 1)[-1], reference.rsplit("/", 1)[-1]]
        for candidate in candidates:
            if candidate.casefold() in aliases:
                return aliases[candidate.casefold()]
        return reference

    edges = []
    for node in _descendants(root, "PrecedenceConstraint"):
        source = _attribute(node, "From")
        target = _attribute(node, "To")
        if not source or not target:
            continue
        source_name = resolve_task(source)
        target_name = resolve_task(target)
        value = _attribute(node, "Value")
        evaluation = _attribute(node, "EvalOp", _attribute(node, "EvaluationOperation"))
        expression = _attribute(node, "Expression")
        expression_label = f"Expression: {expression}" if expression else ""
        condition = "; ".join(
            part for part in (value, evaluation, expression_label) if part
        )
        if not condition:
            condition = "Unconditional"
        edges.append(
            {
                **package_ref,
                "From task": source_name,
                "To task": target_name,
                "Condition": condition,
                "Expression": expression,
            }
        )
    return edges


def _component_rows(
    package_ref: dict[str, str], root: ET.Element, inventory: Inventory
) -> None:
    for pipeline in _descendants(root, "Pipeline"):
        components = list(_descendants(pipeline, "component"))
        endpoints: dict[str, tuple[str, str, str]] = {}
        for component in components:
            component_name = _attribute(component, "name", _attribute(component, "Name"))
            for endpoint in component.iter():
                endpoint_kind = _local_name(endpoint.tag).lower()
                if endpoint_kind not in {"input", "output"}:
                    continue
                endpoint_id = _attribute(endpoint, "id")
                if endpoint_id:
                    endpoints[endpoint_id] = (
                        component_name,
                        _attribute(endpoint, "name"),
                        endpoint_kind,
                    )

        for path in _descendants(pipeline, "path"):
            start = next(_children(path, "startPoint"), None)
            end = next(_children(path, "endPoint"), None)
            if start is None or end is None:
                continue
            source = endpoints.get(_attribute(start, "outputId"))
            target = endpoints.get(_attribute(end, "inputId"))
            if (
                source is None
                or target is None
                or source[2] != "output"
                or target[2] != "input"
            ):
                continue
            inventory.data_flow.append(
                {
                    **package_ref,
                    "From component": source[0],
                    "From output": source[1],
                    "To component": target[0],
                    "To input": target[1],
                    "Path": _attribute(path, "name"),
                }
            )

    components = list(_descendants(root, "component"))
    for component in components:
        name = _attribute(component, "name", _attribute(component, "Name"))
        component_class = _attribute(
            component, "componentClassID", _attribute(component, "ComponentClassID")
        )
        inventory.components.append(
            {
                **package_ref,
                "Component": name,
                "Component type": component_class,
                "Description": _attribute(component, "description"),
            }
        )

        inputs = list(_descendants(component, "input"))
        for input_node in inputs:
            input_name = _attribute(input_node, "name")
            for column in _descendants(input_node, "inputColumn"):
                inventory.mappings.append(
                    {
                        **package_ref,
                        "Component": name,
                        "Input": input_name,
                        "Input column": _attribute(column, "cachedName"),
                        "Lineage ID": _attribute(column, "cachedLineageID"),
                        "External metadata column": _attribute(
                            column, "externalMetadataColumnId"
                        ),
                        "Usage type": _attribute(column, "usageType"),
                    }
                )

        for column in _descendants(component, "outputColumn"):
            output_name = _attribute(column, "name")
            props = _property_values(column)
            expression = props.get("Expression", "") or _attribute(column, "expression")
            if expression:
                inventory.transformations.append(
                    {
                        **package_ref,
                        "Component": name,
                        "Logic type": "Derived column",
                        "Name": output_name,
                        "Expression": expression,
                        "Details": "",
                    }
                )

        props = _property_values(component)
        for key, value in props.items():
            if not value.strip():
                continue
            lowered = key.lower()
            if any(marker in lowered for marker in ("sqlcommand", "sqlstatement")):
                inventory.sql.append(
                    {
                        **package_ref,
                        "Kind": "Data flow source SQL",
                        "Object": name,
                        "SQL / Procedure": value.strip(),
                        "Resolution": f"Component property: {key}",
                    }
                )
            if any(
                marker in lowered
                for marker in (
                    "expression",
                    "condition",
                    "join",
                    "sqlcommand",
                    "sqlstatement",
                    "lookup",
                )
            ):
                inventory.transformations.append(
                    {
                        **package_ref,
                        "Component": name,
                        "Logic type": key,
                        "Name": name,
                        "Expression": value.strip(),
                        "Details": "",
                    }
                )
        for key in ("JoinToReference", "NoMatchBehavior", "TreatDuplicateKeysAsError"):
            value = props.get(key)
            if value:
                inventory.transformations.append(
                    {
                        **package_ref,
                        "Component": name,
                        "Logic type": key,
                        "Name": name,
                        "Expression": "",
                        "Details": value,
                    }
                )

        for node in _descendants(component, "output"):
            output_name = _attribute(node, "name")
            for col in _descendants(node, "outputColumn"):
                inventory.mappings.append(
                    {
                        **package_ref,
                        "Component": name,
                        "Input": output_name,
                        "Input column": _attribute(col, "name"),
                        "Lineage ID": _attribute(col, "lineageId"),
                        "External metadata column": "",
                        "Usage type": "output",
                    }
                )


def _extract_package(
    content: bytes,
    source: str,
    solution_root: Path,
    project_hint: str = "",
) -> tuple[dict[str, Any], Inventory]:
    root = ET.fromstring(content)
    package_name = _package_name(root, Path(source).stem)
    project = _project_name(Path(source), solution_root, project_hint)
    package_ref = {"Package": package_name, "Project": project, "Source file": source}
    inventory = Inventory()

    connection_collections = list(_descendants(root, "ConnectionManagers"))
    connections = [
        connection
        for collection in connection_collections
        for connection in _children(collection, "ConnectionManager")
    ]
    for connection in connections:
        name = _attribute(connection, "ObjectName")
        connection_string = _attribute(connection, "ConnectionString") or next(
            (
                _attribute(node, "ConnectionString")
                for node in connection.iter()
                if _attribute(node, "ConnectionString")
            ),
            "",
        )
        props = _property_values(connection)
        inventory.connections.append(
            {
                **package_ref,
                "Connection": name,
                "Creation name": _attribute(connection, "CreationName"),
                "Connection string": connection_string or props.get("ConnectionString", ""),
                "Expressions": "; ".join(
                    f"{key}={value}" for key, value in props.items() if key.endswith("Expression")
                ),
            }
        )

    variables = list(_descendants(root, "Variable"))
    for variable in variables:
        name = _attribute(variable, "ObjectName")
        value_nodes = list(_children(variable, "VariableValue"))
        value = (value_nodes[0].text or "") if value_nodes else ""
        inventory.variables.append(
            {
                **package_ref,
                "Kind": "Variable",
                "Name": name,
                "Namespace": _attribute(variable, "Namespace"),
                "Data type": _attribute(variable, "DataType"),
                "Value": value,
                "Sensitive": _attribute(variable, "Sensitive"),
            }
        )
    for parameter in _descendants(root, "PackageParameter"):
        parameter_properties = _property_values(parameter)
        inventory.variables.append(
            {
                **package_ref,
                "Kind": "Parameter",
                "Name": _attribute(parameter, "ObjectName"),
                "Namespace": "",
                "Data type": _attribute(parameter, "DataType"),
                "Value": _attribute(parameter, "Value", parameter_properties.get("Value", "")),
                "Sensitive": _attribute(parameter, "Sensitive"),
            }
        )

    tasks = [task for task in _descendants(root, "Executable") if task is not root]
    all_precedence = _precedence(root)
    control_flow = _control_flow_edges(package_ref, root, tasks)
    inventory.control_flow.extend(control_flow)
    incoming: dict[str, list[str]] = {}
    outgoing: dict[str, list[str]] = {}
    for edge in control_flow:
        condition = edge["Condition"]
        incoming.setdefault(edge["To task"], []).append(
            f"{edge['From task']} [{condition}]"
        )
        outgoing.setdefault(edge["From task"], []).append(
            f"{edge['To task']} [{condition}]"
        )
    for task in tasks:
        task_name = _attribute(task, "ObjectName", _attribute(task, "Name"))
        task_type = _task_type(task)
        if not task_name:
            continue
        task_constraints = [
            item
            for item in all_precedence
            if task_name in item
        ]
        inventory.tasks.append(
            {
                **package_ref,
                "Task": task_name,
                "Type": task_type,
                "Precedence constraints": "; ".join(task_constraints),
                "Runs after": "; ".join(incoming.get(task_name, [])),
                "Runs before": "; ".join(outgoing.get(task_name, [])),
            }
        )
        for statement_name, statement in _sql_text(task):
            inventory.sql.append(
                {
                    **package_ref,
                    "Kind": "Embedded SQL",
                    "Object": task_name,
                    "SQL / Procedure": statement,
                    "Resolution": f"Statement property: {statement_name}",
                }
            )
        for node in task.iter():
            for key, value in node.attrib.items():
                statement_name = _local_name(key)
                if "sqlstatement" in statement_name.lower() and value.strip():
                    inventory.sql.append(
                        {
                            **package_ref,
                            "Kind": "Embedded SQL",
                            "Object": task_name,
                            "SQL / Procedure": value.strip(),
                            "Resolution": f"Task attribute: {statement_name}",
                        }
                    )

    _component_rows(package_ref, root, inventory)
    for sql_node in _descendants(root, "SqlStatementSource"):
        sql_text = (sql_node.text or "").strip()
        if sql_text:
            inventory.sql.append(
                {
                    **package_ref,
                    "Kind": "Embedded SQL",
                    "Object": _attribute(sql_node, "DTS:ObjectName", "Package"),
                    "SQL / Procedure": sql_text,
                    "Resolution": "SQL statement source",
                }
            )

    metadata = {
        **package_ref,
        "Package ID": _attribute(root, "ID"),
        "Description": _attribute(
            root, "Description", _property_values(root).get("Description", "")
        ),
        "Task count": len(inventory.tasks),
        "Component count": len(inventory.components),
        "Warnings": "",
        "Transformation summary": "",
        "Risk flags": "",
    }
    return metadata, inventory


def _ispac_entries(path: Path) -> tuple[str, list[tuple[str, bytes]]]:
    with zipfile.ZipFile(path) as archive:
        project = path.stem
        packages = [
            (name, archive.read(name))
            for name in archive.namelist()
            if name.lower().endswith(".dtsx")
        ]
        for name in archive.namelist():
            if name.lower().endswith(("project.manifest", ".manifest")):
                try:
                    manifest = ET.fromstring(archive.read(name))
                except ET.ParseError:
                    continue
                candidate = next(
                    (
                        value
                        for key, value in manifest.attrib.items()
                        if _local_name(key).lower() in {"projectname", "name"}
                    ),
                    "",
                )
                if candidate:
                    project = candidate
                    break
        return project, packages


def parse_solution(input_path: str | Path) -> Inventory:
    """Parse a solution directory, one DTSX, and/or an ISPAC archive."""
    location = Path(input_path).expanduser().resolve()
    if not location.exists():
        raise FileNotFoundError(f"Input path does not exist: {location}")
    solution_root = location if location.is_dir() else location.parent
    if location.is_dir():
        solution_files = [path for path in solution_root.rglob("*") if path.is_file()]
        loose_files = sorted(path for path in solution_files if path.suffix.lower() == ".dtsx")
        ispac_files = sorted(path for path in solution_files if path.suffix.lower() == ".ispac")
    else:
        loose_files = [location] if location.suffix.lower() == ".dtsx" else []
        ispac_files = [location] if location.suffix.lower() == ".ispac" else []
    if not loose_files and not ispac_files:
        raise ValueError(f"No .dtsx or .ispac files found under {location}")

    result = Inventory()
    seen_hashes: set[str] = set()
    seen_names: set[tuple[str, str]] = set()

    def add_package(content: bytes, source: str, project_hint: str = "") -> None:
        digest = hashlib.sha256(content).hexdigest()
        if digest in seen_hashes:
            result.warnings.append(f"Skipped duplicate package content: {source}")
            return
        try:
            metadata, package_data = _extract_package(
                content, source, solution_root, project_hint
            )
        except ET.ParseError as exc:
            result.warnings.append(f"Could not parse {source}: {exc}")
            return
        identity = (str(metadata["Project"]).casefold(), str(metadata["Package"]).casefold())
        if identity in seen_names:
            result.warnings.append(
                f"Skipped duplicate package identity {metadata['Package']} ({metadata['Project']}): {source}"
            )
            return
        seen_hashes.add(digest)
        seen_names.add(identity)
        result.packages.append(metadata)
        for field in (
            "tasks",
            "control_flow",
            "components",
            "data_flow",
            "mappings",
            "transformations",
            "sql",
            "connections",
            "variables",
        ):
            getattr(result, field).extend(getattr(package_data, field))

    for package_path in loose_files:
        try:
            content = package_path.read_bytes()
        except OSError as exc:
            result.warnings.append(f"Could not read package {package_path}: {exc}")
            continue
        add_package(content, str(package_path), _project_name(package_path, solution_root))
    for archive_path in ispac_files:
        try:
            project_name, entries = _ispac_entries(archive_path)
        except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
            result.warnings.append(f"Could not read ISPAC {archive_path}: {exc}")
            continue
        for member, content in entries:
            add_package(
                content,
                f"{archive_path}!{member}",
                project_name,
            )

    if not result.packages:
        result.warnings.append("No valid SSIS packages could be parsed.")
    return result

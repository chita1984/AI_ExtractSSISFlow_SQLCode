"""Local Streamlit interface."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import streamlit as st

from .excel import timestamped_output
from .pipeline import run_pipeline


def _dot_quote(value: str) -> str:
    escaped = (
        str(value)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", " ")
        .replace("\n", "\\n")
    )
    return f'"{escaped}"'


def _control_flow_diagram(
    tasks: list[dict[str, str]], edges: list[dict[str, str]]
) -> str:
    lines = [
        "digraph SSIS {",
        "  rankdir=LR;",
        '  graph [bgcolor="transparent", nodesep="0.5", ranksep="0.8"];',
        '  node [shape=box, style="rounded,filled", fillcolor="#EAF2F8", color="#4472C4", fontname="Arial"];',
        '  edge [color="#666666", fontname="Arial", fontsize=9];',
    ]
    node_ids: dict[str, str] = {}
    for index, task in enumerate(tasks):
        name = str(task.get("Task", "Unnamed task"))
        node_id = f"task_{index}"
        node_ids.setdefault(name, node_id)
        lines.append(f"  {node_id} [label={_dot_quote(name)}];")
    for index, edge in enumerate(edges):
        source = edge.get("From task", "")
        target = edge.get("To task", "")
        for endpoint_index, name in enumerate((source, target)):
            if name not in node_ids:
                node_id = f"external_{index}_{endpoint_index}"
                node_ids[name] = node_id
                lines.append(f"  {node_id} [label={_dot_quote(name)}];")
        condition = edge.get("Condition", "")
        label = f" [label={_dot_quote(condition)}]" if condition else ""
        lines.append(f"  {node_ids[source]} -> {node_ids[target]}{label};")
    lines.append("}")
    return "\n".join(lines)


def _data_flow_diagram(
    components: list[dict[str, str]], edges: list[dict[str, str]]
) -> str:
    lines = [
        "digraph DataFlow {",
        "  rankdir=LR;",
        '  graph [bgcolor="transparent", nodesep="0.5", ranksep="0.8"];',
        '  node [shape=box, style="rounded,filled", fillcolor="#E8F5E9", color="#388E3C", fontname="Arial"];',
        '  edge [color="#52677D", fontname="Arial", fontsize=9];',
    ]
    node_ids: dict[str, str] = {}
    for index, component in enumerate(components):
        name = str(component.get("Component", "Unnamed component"))
        node_id = f"component_{index}"
        node_ids.setdefault(name, node_id)
        component_type = str(component.get("Component type", ""))
        label = f"{name}\n{component_type}" if component_type else name
        lines.append(f"  {node_id} [label={_dot_quote(label)}];")
    for index, edge in enumerate(edges):
        source = edge.get("From component", "")
        target = edge.get("To component", "")
        for endpoint_index, name in enumerate((source, target)):
            if name not in node_ids:
                node_id = f"external_component_{index}_{endpoint_index}"
                node_ids[name] = node_id
                lines.append(f"  {node_id} [label={_dot_quote(name)}];")
        endpoint_label = " -> ".join(
            part for part in (edge.get("From output", ""), edge.get("To input", "")) if part
        )
        label = f" [label={_dot_quote(endpoint_label)}]" if endpoint_label else ""
        lines.append(f"  {node_ids[source]} -> {node_ids[target]}{label};")
    lines.append("}")
    return "\n".join(lines)


def main() -> None:
    st.set_page_config(page_title="AI Extract SSIS & SQL", page_icon="📦")
    st.title("AI Extract SSIS Flow & SQL Code")
    st.write("Upload a solution directory or an ISPAC archive to generate an Excel inventory.")
    folder_uploads = st.file_uploader(
        "Solution folder",
        type=["dtsx", "ispac", "dtproj", "conmgr"],
        accept_multiple_files="directory",
    )
    archive_upload = st.file_uploader("Or choose one .ispac file", type=["ispac"])
    sql_uploads = st.file_uploader(
        "Optional SQL code files",
        type=["sql"],
        accept_multiple_files=True,
        help="Stored procedure definitions and SQL logic will be added to the workbook.",
    )
    output_directory = st.text_input(
        "Excel export folder",
        value=str(Path.cwd() / "output"),
        help="The workbook is saved here with a timestamped filename and is also available to download.",
    )
    database_connection = st.text_input(
        "Optional SQL Server connection string",
        value=os.getenv("SSIS_DB_CONNECTION", ""),
        type="password",
        help="Used only to retrieve referenced stored procedure definitions.",
    )
    use_llm = st.checkbox("Add optional LangChain summaries and risk flags")

    if st.button("Run inventory", type="primary"):
        st.session_state.pop("inventory_result", None)
        uploaded = list(folder_uploads or [])
        if archive_upload is not None:
            uploaded.append(archive_upload)
        if not uploaded:
            st.error("Choose a solution folder or an ISPAC file first.")
            return
        if not output_directory.strip():
            st.error("Enter a folder path for the Excel workbook.")
            return
        progress = st.progress(0, text="Preparing uploaded files...")

        with tempfile.TemporaryDirectory(prefix="ssis_inventory_") as temporary:
            root = Path(temporary)
            recognized = 0
            for item in uploaded:
                relative = Path(item.name.replace("\\", "/"))
                if relative.is_absolute() or ".." in relative.parts:
                    st.error(f"Rejected unsafe upload path: {item.name}")
                    return
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(item.getvalue())
                if target.suffix.lower() in {".dtsx", ".ispac"}:
                    recognized += 1
            sql_paths = []
            for item in sql_uploads or []:
                relative = Path(item.name.replace("\\", "/"))
                if relative.is_absolute() or ".." in relative.parts:
                    st.error(f"Rejected unsafe SQL upload path: {item.name}")
                    return
                target = root / "provided_sql" / relative.name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(item.getvalue())
                sql_paths.append(target)
            if not recognized:
                st.error("The upload does not contain any .dtsx or .ispac files.")
                return
            progress.progress(35, text="Parsing SSIS packages...")
            try:
                output, inventory = run_pipeline(
                    root,
                    timestamped_output(output_directory.strip()),
                    database_connection=database_connection or None,
                    use_llm=use_llm,
                    sql_files=sql_paths,
                )
            except (OSError, ValueError, RuntimeError) as exc:
                st.error(f"Inventory failed: {exc}")
                return
            progress.progress(100, text="Workbook ready")
            st.session_state["inventory_result"] = (str(output), inventory)

    result = st.session_state.get("inventory_result")
    if result:
        output_path, inventory = result
        output = Path(output_path)
        st.success(
            f"Inventoried {len(inventory.packages)} package(s). "
            f"Workbook saved to: {output}"
        )
        for warning in inventory.warnings:
            st.warning(warning)
        st.download_button(
            "Download Excel workbook",
            data=output.read_bytes(),
            file_name=output.name,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

        if inventory.tasks:
            st.subheader("Execution order")
            st.caption(
                "Arrows show SSIS precedence constraints. Tasks without a dependency "
                "between them may run in parallel."
            )
            package_options = {
                f"{package.get('Project', '')} / {package.get('Package', '')}".strip(" /"): (
                    package.get("Project", ""),
                    package.get("Package", ""),
                )
                for package in inventory.packages
            }
            selected = st.selectbox("Package flow", list(package_options))
            project, package_name = package_options[selected]
            package_tasks = [
                row
                for row in inventory.tasks
                if row.get("Project") == project and row.get("Package") == package_name
            ]
            package_edges = [
                row
                for row in inventory.control_flow
                if row.get("Project") == project and row.get("Package") == package_name
            ]
            st.dataframe(
                [
                    {
                        "Step": row.get("Task", ""),
                        "Task type": row.get("Type", ""),
                        "Runs after": row.get("Runs after", "") or "Starts independently",
                        "Runs before": row.get("Runs before", "") or "No dependent step",
                    }
                    for row in package_tasks
                ],
                width="stretch",
                hide_index=True,
            )
            if package_edges:
                st.graphviz_chart(_control_flow_diagram(package_tasks, package_edges))
            else:
                st.info(
                    "No explicit precedence constraints were found for this package; "
                    "the package XML does not define a step order to draw."
                )

            st.subheader("Data movement")
            package_components = [
                row
                for row in inventory.components
                if row.get("Project") == project and row.get("Package") == package_name
            ]
            package_data_edges = [
                row
                for row in inventory.data_flow
                if row.get("Project") == project and row.get("Package") == package_name
            ]
            if package_components:
                st.graphviz_chart(
                    _data_flow_diagram(package_components, package_data_edges)
                )
                if not package_data_edges:
                    st.info(
                        "Components were found, but no component path connections could "
                        "be extracted. The diagram does not assume an order."
                    )
            else:
                st.info("No data-flow components were found for this package.")


if __name__ == "__main__":
    main()

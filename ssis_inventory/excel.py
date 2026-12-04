"""Excel workbook generation for normalized SSIS inventory data."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import textwrap
from typing import Any

from openpyxl import Workbook
from openpyxl.drawing.image import Image as ExcelImage
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .descriptions import describe_sql, describe_transformation
from .execution_diagram import create_execution_flow_image
from .models import Inventory

_HEADERS = {
    "Tasks": [
        "Package", "Task",
        "Runs after", "Runs before", "Precedence constraints",
    ],
    "Control Flow": [
        "Package", "From task", "To task", "Condition", "Expression",
    ],
    "Execution order": [
        "Package", "Step", "Runs after", "Runs before",
    ],
    "Column Mappings": [
        "Package", "Lineage ID", "External metadata column",
    ],
    "Transformation Logic": [
        "Package", "Component", "Name", "Detail description", "Expression", "Details",
    ],
    "SQL and Procedures": [
        "Package", "Object", "Detail description", "SQL / Procedure",
    ],
    "Connections": [
        "Package", "Connection", "Creation name", "Connection string", "Expressions",
    ],
    "Variables-Parameters": [
        "Package", "Kind", "Name", "Namespace", "Data type", "Value", "Sensitive",
    ],
    "Warnings": ["Warning"],
}


def _add_execution_flow_diagrams(workbook: Workbook, inventory: Inventory) -> None:
    worksheet = workbook.create_sheet("Execution Flow Diagrams")
    worksheet.column_dimensions["A"].width = 28
    worksheet.column_dimensions["B"].width = 30
    row_index = 1
    for package in inventory.packages:
        project = package.get("Project", "")
        package_name = package.get("Package", "")
        tasks = [
            row
            for row in inventory.tasks
            if row.get("Project") == project and row.get("Package") == package_name
        ]
        edges = [
            row
            for row in inventory.control_flow
            if row.get("Project") == project and row.get("Package") == package_name
        ]
        if not tasks:
            continue
        worksheet.cell(row_index, 1, "Project")
        worksheet.cell(row_index, 2, project)
        worksheet.cell(row_index + 1, 1, "Package")
        worksheet.cell(row_index + 1, 2, package_name)
        for cell in (worksheet.cell(row_index, 1), worksheet.cell(row_index + 1, 1)):
            cell.font = Font(bold=True, color="1F4E78")

        diagram = create_execution_flow_image(tasks, edges)
        if diagram is None:
            continue
        image = ExcelImage(diagram)
        image.anchor = f"A{row_index + 3}"
        worksheet.add_image(image)
        if not edges:
            worksheet.cell(
                row_index + 2,
                1,
                "No precedence constraints were extracted; tasks are shown without assumed order.",
            )
        row_index += max(24, int(image.height / 20) + 6)

    if row_index == 1:
        worksheet["A1"] = "No control-flow tasks were found in the parsed packages."
    worksheet.freeze_panes = "A1"


def _row_value(sheet_name: str, row: dict[str, Any], header: str) -> Any:
    if header == "Detail description":
        if sheet_name == "SQL and Procedures":
            return describe_sql(str(row.get("SQL / Procedure", "")))
        if sheet_name == "Transformation Logic":
            return describe_transformation(row)
    return row.get(header, "")


def write_workbook(inventory: Inventory, output_path: str | Path) -> Path:
    """Write all inventory tables, including empty sheets with headers."""
    destination = Path(output_path).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    workbook.remove(workbook.active)
    header_fill = PatternFill("solid", fgColor="1F4E78")
    header_font = Font(color="FFFFFF", bold=True)

    for sheet_name, rows in inventory.tables().items():
        worksheet = workbook.create_sheet(sheet_name)
        headers = _HEADERS[sheet_name]
        worksheet.append(headers)
        for cell in worksheet[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(vertical="top", wrap_text=True)
        for row in rows:
            worksheet.append(
                [_row_value(sheet_name, row, header) for header in headers]
            )
        worksheet.freeze_panes = {
            "Transformation Logic": "E2",
            "SQL and Procedures": "D2",
        }.get(sheet_name, "A2")
        worksheet.auto_filter.ref = worksheet.dimensions
        if "Detail description" in headers:
            description_column = headers.index("Detail description") + 1
            for row_index in range(2, worksheet.max_row + 1):
                cell = worksheet.cell(row_index, description_column)
                description = str(cell.value or "")
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                wrapped_lines = textwrap.wrap(description, width=72) or [""]
                worksheet.row_dimensions[row_index].height = min(
                    240, max(30, len(wrapped_lines) * 15)
                )
        for column in worksheet.columns:
            max_length = max(
                (len(str(cell.value)) for cell in column if cell.value is not None),
                default=0,
            )
            worksheet.column_dimensions[get_column_letter(column[0].column)].width = min(
                max(max_length + 2, 12), 80
            )

    _add_execution_flow_diagrams(workbook, inventory)
    workbook.properties.title = "AI Extract SSIS Flow & SQL Code"
    workbook.properties.created = datetime.now()
    workbook.save(destination)
    return destination


def timestamped_output(directory: str | Path = ".") -> Path:
    """Choose a timestamped workbook path in the requested directory."""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return Path(directory) / f"ssis_inventory_{timestamp}.xlsx"

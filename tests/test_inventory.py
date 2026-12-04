from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from openpyxl import load_workbook

from ssis_inventory.database import resolve_procedures
from ssis_inventory.descriptions import describe_sql
from ssis_inventory.excel import write_workbook
from ssis_inventory.parser import parse_solution
from ssis_inventory.pipeline import run_pipeline
from ssis_inventory.ui import _control_flow_diagram


SAMPLE = b"""<?xml version="1.0"?>
<DTS:Executable xmlns:DTS="www.microsoft.com/SqlServer/Dts"
 xmlns:p="www.microsoft.com/SqlServer/Dts/Pipeline"
 DTS:ExecutableType="Microsoft.Package" DTS:ObjectName="LoadCustomers">
 <DTS:ConnectionManagers>
  <DTS:ConnectionManager DTS:ObjectName="SourceDb" DTS:CreationName="OLEDB">
   <DTS:ObjectData><DTS:ConnectionManager DTS:ConnectionString="Server=host;Database=db"/></DTS:ObjectData>
  </DTS:ConnectionManager>
 </DTS:ConnectionManagers>
 <DTS:Variables><DTS:Variable DTS:ObjectName="BatchId" DTS:Namespace="User"
 DTS:DataType="3"><DTS:VariableValue>10</DTS:VariableValue></DTS:Variable></DTS:Variables>
 <DTS:Executables>
  <DTS:Executable DTS:ObjectName="RunProc" DTS:CreationName="Microsoft.ExecuteSQLTask">
   <DTS:ObjectData><SqlTask:SqlTaskData xmlns:SqlTask="www.microsoft.com/sqlserver/dts/tasks/sqltask"
    SqlTask:SqlStatementSource="EXEC dbo.Load_Customers"/></DTS:ObjectData>
  </DTS:Executable>
  <DTS:Executable DTS:ObjectName="Flow" DTS:CreationName="Microsoft.Pipeline">
   <DTS:ObjectData><p:Pipeline><p:components>
    <p:component id="source" name="Source" componentClassID="OLEDBSource">
     <p:outputs><p:output id="source-out" name="Output"/></p:outputs>
    </p:component>
    <p:component id="derive" name="Derive" componentClassID="DerivedColumn">
     <p:properties><p:property name="SqlCommand">SELECT CustomerId FROM dbo.Customers</p:property></p:properties>
     <p:inputs><p:input id="derive-in" name="Input"/></p:inputs>
     <p:outputs><p:output id="derive-out" name="Output"><p:outputColumns><p:outputColumn name="FullName">
      <p:properties><p:property name="Expression">First + Last</p:property></p:properties>
     </p:outputColumn></p:outputColumns></p:output></p:outputs>
    </p:component>
    <p:component id="destination" name="Destination" componentClassID="OLEDBDestination">
     <p:inputs><p:input id="destination-in" name="Input"/></p:inputs>
    </p:component>
   </p:components>
   <p:paths>
    <p:path name="Source to Derive"><p:startPoint outputId="source-out"/><p:endPoint inputId="derive-in"/></p:path>
    <p:path name="Derive to Destination"><p:startPoint outputId="derive-out"/><p:endPoint inputId="destination-in"/></p:path>
   </p:paths>
   </p:Pipeline></DTS:ObjectData>
  </DTS:Executable>
 </DTS:Executables>
 <DTS:PrecedenceConstraints><DTS:PrecedenceConstraint DTS:From="RunProc" DTS:To="Flow"
 DTS:EvalOp="Constraint" DTS:Value="Success"/></DTS:PrecedenceConstraints>
</DTS:Executable>"""


class InventoryTests(unittest.TestCase):
    def test_sql_description_explains_source_to_destination_tables(self) -> None:
        insert_description = describe_sql(
            """
            INSERT INTO [warehouse].[CustomerArchive] (CustomerId)
            SELECT c.CustomerId
            FROM [stage].[Customers] AS c
            JOIN [stage].[CustomerType] AS t ON t.Id = c.TypeId
            WHERE c.IsActive = 1;
            """
        )
        self.assertIn(
            "Moves rows from `stage.Customers` and `stage.CustomerType` "
            "into `warehouse.CustomerArchive`.",
            insert_description,
        )
        self.assertIn("Filters rows", insert_description)

        update_description = describe_sql(
            """
            UPDATE c SET c.IsActive = s.IsActive
            FROM dbo.Customers AS c
            JOIN dbo.CustomerStatus AS s ON s.CustomerId = c.Id;
            """
        )
        self.assertIn(
            "Updates `dbo.Customers` using matching data from `dbo.CustomerStatus`.",
            update_description,
        )

        merge_description = describe_sql(
            """
            MERGE INTO dbo.Customer AS target
            USING stage.Customer AS source
            ON target.Id = source.Id
            WHEN MATCHED THEN UPDATE SET target.Name = source.Name;
            """
        )
        self.assertIn(
            "Synchronizes data from `stage.Customer` into `dbo.Customer`.",
            merge_description,
        )

        unresolved_description = describe_sql("EXEC dbo.Load_Customers")
        self.assertIn("internal source and destination tables are not shown", unresolved_description)

    def test_parse_dtsx_and_deduplicate_ispac_copy(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "LoadCustomers.dtsx").write_bytes(SAMPLE)
            with zipfile.ZipFile(root / "Project.ispac", "w") as archive:
                archive.writestr("LoadCustomers.dtsx", SAMPLE)
            result = parse_solution(root)
            self.assertEqual(len(result.packages), 1)
            self.assertEqual(result.packages[0]["Package"], "LoadCustomers")
            self.assertEqual(len(result.tasks), 2)
            self.assertEqual(
                result.tasks[0]["Precedence constraints"],
                "From=RunProc | To=Flow | EvalOp=Constraint | Value=Success",
            )
            self.assertEqual(result.tasks[0]["Runs before"], "Flow [Success; Constraint]")
            self.assertEqual(result.tasks[1]["Runs after"], "RunProc [Success; Constraint]")
            self.assertEqual(result.control_flow[0]["From task"], "RunProc")
            self.assertEqual(result.control_flow[0]["To task"], "Flow")
            self.assertTrue(any(row["Expression"] == "First + Last" for row in result.transformations))
            self.assertTrue(any("SELECT CustomerId" in row["SQL / Procedure"] for row in result.sql))
            self.assertEqual(len(result.data_flow), 2)
            self.assertEqual(result.data_flow[0]["From component"], "Source")
            self.assertEqual(result.data_flow[0]["To component"], "Derive")
            self.assertEqual(result.connections[0]["Connection string"], "Server=host;Database=db")
            self.assertEqual(result.variables[0]["Value"], "10")
            self.assertIn("Skipped duplicate", result.warnings[0])

    def test_missing_database_records_unresolved_procedure(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "LoadCustomers.dtsx"
            path.write_bytes(SAMPLE)
            result = parse_solution(path)
            unresolved = resolve_procedures(result, None)
            self.assertEqual(unresolved, ["dbo.Load_Customers"])
            self.assertTrue(any("Not resolved" in row["Resolution"] for row in result.sql))

    def test_excel_has_expected_sheets_and_filters(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "LoadCustomers.dtsx"
            path.write_bytes(SAMPLE)
            result = parse_solution(path)
            output = write_workbook(result, Path(temporary) / "inventory.xlsx")
            workbook = load_workbook(output, read_only=False)
            self.assertEqual(
                workbook.sheetnames,
                [
                    "Tasks", "Control Flow", "Execution order", "Column Mappings",
                    "Transformation Logic", "SQL and Procedures", "Connections",
                    "Variables-Parameters", "Warnings", "Execution Flow Diagrams",
                ],
            )
            expected_headers = {
                "Tasks": [
                    "Package", "Task", "Runs after", "Runs before",
                    "Precedence constraints",
                ],
                "Control Flow": ["Package", "From task", "To task", "Condition", "Expression"],
                "Execution order": ["Package", "Step", "Runs after", "Runs before"],
                "Column Mappings": [
                    "Package", "Lineage ID", "External metadata column",
                ],
                "Transformation Logic": [
                    "Package", "Component", "Name", "Detail description",
                    "Expression", "Details",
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
            for sheet_name, headers in expected_headers.items():
                self.assertEqual(
                    [cell.value for cell in workbook[sheet_name][1]],
                    headers,
                    sheet_name,
                )
            self.assertEqual(workbook["Tasks"].freeze_panes, "A2")
            self.assertTrue(workbook["Tasks"].auto_filter.ref)
            self.assertEqual(workbook["Control Flow"]["B2"].value, "RunProc")
            self.assertEqual(workbook["Execution order"]["B2"].value, "RunProc")
            self.assertEqual(
                workbook["Execution order"]["D2"].value,
                "Flow [Success; Constraint]",
            )
            self.assertNotIn("Charts", workbook.sheetnames)
            self.assertNotIn("Data Flow", workbook.sheetnames)
            self.assertNotIn("Data Flow Diagrams", workbook.sheetnames)
            self.assertNotIn("Packages overview", workbook.sheetnames)
            self.assertNotIn("Data Flow Components", workbook.sheetnames)
            self.assertEqual(len(workbook["Execution Flow Diagrams"]._images), 1)
            self.assertIn(
                "Calculates output `FullName`",
                workbook["Transformation Logic"]["D2"].value,
            )
            self.assertTrue(workbook["Transformation Logic"]["D2"].alignment.wrap_text)
            self.assertEqual(workbook["Transformation Logic"].freeze_panes, "E2")

    def test_control_flow_graph_shows_dependency_direction(self) -> None:
        graph = _control_flow_diagram(
            [{"Task": "Extract"}, {"Task": "Load"}],
            [
                {
                    "From task": "Extract",
                    "To task": "Load",
                    "Condition": "Success",
                }
            ],
        )
        self.assertIn('task_0 [label="Extract"]', graph)
        self.assertIn('task_0 -> task_1 [label="Success"]', graph)

    def test_data_flow_graph_shows_component_connections(self) -> None:
        from ssis_inventory.ui import _data_flow_diagram

        graph = _data_flow_diagram(
            [{"Component": "Source"}, {"Component": "Derived"}, {"Component": "Destination"}],
            [
                {"From component": "Source", "To component": "Derived"},
                {"From component": "Derived", "To component": "Destination"},
            ],
        )
        self.assertIn("component_0 -> component_1", graph)
        self.assertIn("component_1 -> component_2", graph)

    def test_control_flow_includes_expression_condition(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "LoadCustomers.dtsx"
            path.write_bytes(
                SAMPLE.replace(
                    b'DTS:Value="Success"',
                    b'DTS:Expression="@[User::Continue]"',
                )
            )
            result = parse_solution(path)
            self.assertEqual(
                result.control_flow[0]["Condition"],
                "Constraint; Expression: @[User::Continue]",
            )
            self.assertIn(
                "Expression: @[User::Continue]",
                result.tasks[0]["Runs before"],
            )

    def test_pipeline_writes_workbook_without_optional_services(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "LoadCustomers.dtsx").write_bytes(SAMPLE)
            output, result = run_pipeline(root, root / "inventory.xlsx")
            self.assertTrue(output.is_file())
            self.assertTrue(any("not resolved" in warning for warning in result.warnings))

    def test_invalid_package_gap_is_written_to_workbook(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "broken.dtsx").write_text("<not-closed", encoding="utf-8")
            result = parse_solution(root)
            output = write_workbook(result, root / "inventory.xlsx")
            workbook = load_workbook(output)
            self.assertIn("Could not parse", workbook["Warnings"]["A2"].value)

    def test_optional_sql_file_adds_definition_and_logic(self) -> None:
        sql = """CREATE OR ALTER PROCEDURE [dbo].[Load_Customers]
AS
BEGIN
    SELECT CustomerId FROM dbo.Customers WHERE IsActive = 1;
    UPDATE dbo.Customers SET Seen = 1;
END
GO
"""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / "LoadCustomers.dtsx"
            package.write_bytes(SAMPLE)
            sql_path = root / "procedures.sql"
            sql_path.write_text(sql, encoding="utf-8")
            output, result = run_pipeline(
                package,
                root / "inventory.xlsx",
                sql_files=[sql_path],
            )
            definition = next(
                row for row in result.sql if row["Kind"] == "SQL file definition"
            )
            self.assertEqual(definition["Package"], "LoadCustomers")
            self.assertIn("CREATE OR ALTER PROCEDURE", definition["SQL / Procedure"])
            self.assertTrue(
                any(row["Logic type"] == "SQL WHERE" for row in result.transformations)
            )
            self.assertTrue(
                any(row["Logic type"] == "SQL UPDATE" for row in result.transformations)
            )
            workbook = load_workbook(output)
            definition_row = next(
                row
                for row in workbook["SQL and Procedures"].iter_rows(min_row=2)
                if "CREATE OR ALTER PROCEDURE" in str(row[3].value)
            )
            sql_description = definition_row[2].value
            self.assertIn("Defines database object", sql_description)
            self.assertIn("Reads data from `dbo.Customers`", sql_description)
            self.assertIn("Filters rows", sql_description)
            self.assertIn("Updates rows in `dbo.Customers`", sql_description)
            self.assertTrue(definition_row[2].alignment.wrap_text)
            self.assertEqual(workbook["SQL and Procedures"].freeze_panes, "D2")
            self.assertTrue(
                any(
                    "CREATE OR ALTER PROCEDURE" in str(row[3].value)
                    for row in workbook["SQL and Procedures"].iter_rows(min_row=2)
                )
            )


if __name__ == "__main__":
    unittest.main()

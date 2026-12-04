# AI Extract SSIS Flow & SQL Code

Python utility for extracting SSIS package metadata from `.dtsx` files and `.ispac`
archives, optionally resolving stored procedures from SQL Server, and exporting a
timestamped Excel workbook.

## What is extracted

The XML parser reads SSIS package metadata directly, including package/project
identity, connections, control-flow executables and precedence constraints, data-flow
components, lineage and external-column metadata, expressions, variables, parameters,
and SQL statement properties. Packages embedded in ISPAC archives are included;
duplicate package content and duplicate project/package identities are skipped.

The workbook contains **Tasks**, **Control Flow**, **Execution order**, **Column Mappings**,
**Transformation Logic**, **SQL and Procedures**, **Connections**, **Variables-Parameters**,
**Warnings**, and **Execution Flow Diagrams** sheets.
Control Flow lists each task dependency and condition; Tasks also shows each task's
upstream and downstream steps. The UI presents control flow as a directed diagram.
Execution order provides a UI-style step table with task type and upstream/downstream
dependencies. Execution Flow Diagrams embeds the task-dependency graph shown in the UI.
Data-flow tables and diagrams remain available in the UI but are omitted from Excel.
Transformation Logic and SQL and Procedures include a **Detail description** column
that explains common operations in plain English using deterministic, offline rules.
Where the SQL names tables, descriptions identify the source tables and destination
tables for common `INSERT`, `UPDATE`, `DELETE`, and `MERGE` statements. They also call
out joins and filters. If a package only calls a stored procedure and its definition
was not provided or resolved, the description notes that the procedure's internal
table flow is not visible. These are best-effort summaries; dynamic SQL and complex
SQL should be reviewed for full semantics. Workbook sheets keep package names and
selected task/logic details, with filters, frozen headers, and adjusted column widths.
Parse and resolution gaps appear on the **Warnings** sheet.

Stored procedure references are marked unresolved when no database connection is
provided. Supplying a SQL Server connection string enables best-effort lookup of
procedure definitions using `pyodbc`. The connection string is never written to the
workbook. Database access is optional.

You can optionally provide one or more `.sql` files. SQL object definitions and
standalone scripts are added to **SQL and Procedures**; detected operations such as
`SELECT`, `JOIN`, `WHERE`, `CASE`, `INSERT`, `UPDATE`, and `MERGE` are listed in
**Transformation Logic** with their source file and code. When a provided stored
procedure definition matches a procedure called by a package, it is linked to that
package and marked as resolved from the SQL file. This step is optional and does not
change the normal package-only workflow.

LLM interpretation is opt-in. It uses LangChain's `init_chat_model` and defaults to
`openai:gpt-4o-mini`; configure provider credentials as required by LangChain and
optionally set `SSIS_LLM_MODEL` to another supported model. Extracted package data
remains the source of truth. To run fully offline, do not pass `--llm` or enable the
UI checkbox.

## Setup

Python 3.10 or later is recommended.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

For optional LLM support:

```powershell
pip install langchain langchain-openai
$env:OPENAI_API_KEY = "..."
```

For database procedure lookup, install an appropriate Microsoft ODBC Driver for SQL
Server and provide a `pyodbc` connection string.

## CLI

Inventory a solution directory, one `.dtsx`, or an `.ispac` file:

```powershell
python -m ssis_inventory.cli "C:\path\to\ssis-solution" --output-dir ".\output"
```

Optionally include SQL scripts (repeat `--sql-file` for multiple files):

```powershell
python -m ssis_inventory.cli "C:\path\to\ssis-solution" `
  --sql-file "C:\path\to\procedures.sql" `
  --sql-file "C:\path\to\views.sql"
```

Optional database resolution and LLM enrichment:

```powershell
python -m ssis_inventory.cli "C:\path\to\ssis-solution" `
  --database-connection "DRIVER={ODBC Driver 18 for SQL Server};SERVER=server;DATABASE=db;Trusted_Connection=yes;TrustServerCertificate=yes" `
  --llm
```

The `--database-connection` option can instead be supplied with the
`SSIS_DB_CONNECTION` environment variable. The workbook name includes a timestamp.

## Local UI

```powershell
python -m streamlit run app.py
```

Upload a directory containing packages (or a single ISPAC), optionally add SQL
code files, enter a database connection string, choose whether to enable the LLM
step, and set the **Excel export folder**. The timestamped workbook is saved in
that folder and is also available through the download button.

## Deploy on Streamlit Community Cloud

**Live app:** [AI Extract SSIS Flow & SQL Code](https://chita1984-ai-extractssisflow-sqlcode-app-zy7shx.streamlit.app/)

Push this repository to GitHub, then create an app in
[Streamlit Community Cloud](https://share.streamlit.io/) using `app.py` as the
entrypoint. The app installs dependencies from `requirements.txt`. No secrets
are required for the package-only workflow; database lookup is optional and its
connection string can be entered in the app.

## Independent components and tests

`ssis_inventory.parser.parse_solution`, `database.resolve_procedures`,
`llm.add_llm_interpretations`, `excel.write_workbook`, and `pipeline.run_pipeline`
can be exercised independently. Run the standard-library tests with:

```powershell
python -m unittest discover -s tests -v
```

The parser/exporter are deterministic and work without a database or LLM service.

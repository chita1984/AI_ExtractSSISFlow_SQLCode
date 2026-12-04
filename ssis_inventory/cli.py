"""Command-line entry point."""

from __future__ import annotations

import argparse
import os

from .excel import timestamped_output
from .pipeline import run_pipeline


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Inventory SSIS DTSX/ISPAC packages into an Excel workbook."
    )
    parser.add_argument("input", help="Solution folder, .dtsx, or .ispac file")
    parser.add_argument("--output-dir", default=".", help="Directory for timestamped workbook")
    parser.add_argument(
        "--database-connection",
        default=os.getenv("SSIS_DB_CONNECTION"),
        help="Optional pyodbc SQL Server connection string (or SSIS_DB_CONNECTION)",
    )
    parser.add_argument("--llm", action="store_true", help="Enable optional LangChain summaries")
    parser.add_argument(
        "--sql-file",
        action="append",
        default=[],
        metavar="PATH",
        help="Optional SQL script to include (may be specified multiple times)",
    )
    args = parser.parse_args()

    output, inventory = run_pipeline(
        args.input,
        output_path=timestamped_output(args.output_dir),
        database_connection=args.database_connection,
        use_llm=args.llm,
        sql_files=args.sql_file,
    )
    output = output.resolve()
    print(f"Workbook: {output}")
    print(f"Packages: {len(inventory.packages)}")
    for warning in inventory.warnings:
        print(f"Warning: {warning}")


if __name__ == "__main__":
    main()

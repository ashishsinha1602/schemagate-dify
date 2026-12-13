import json
from collections.abc import Generator
from typing import Any

from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage

from database import (
    QueryRefused,
    SetupError,
    caller,
    logger,
    open_database,
    query,
    whole_number,
)

EMPTY = {"columns": [], "rows": [], "row_count": 0, "more_rows": False}


class RunQueryTool(Tool):
    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage]:
        result, error = EMPTY, ""
        try:
            result = query(
                open_database(self.runtime.credentials),
                str(tool_parameters.get("sql") or "").strip(),
                whole_number(tool_parameters.get("max_rows"), default=50, highest=500),
                caller(tool_parameters.get("roles")),
            )
        except SetupError:
            logger.warning("schemagate could not open the database")
            error = "The database is not available. Ask the app's owner to check the schemagate settings."
        except QueryRefused as refused:
            error = str(refused)

        yield self.create_text_message(
            f"Error: {error}" if error else json.dumps(result, ensure_ascii=False)
        )
        for name, value in {**result, "error": error}.items():
            yield self.create_variable_message(name, value)

from collections.abc import Generator
from typing import Any

from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage

from database import SetupError, caller, logger, open_database, select, whole_number

# Said both when nothing matches and when nothing is visible, so the reply never
# reveals that a restricted table exists.
NOTHING_FOUND = "No tables are available to answer this question."


class SelectTablesTool(Tool):
    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage]:
        question = str(tool_parameters.get("question") or "").strip()
        if not question:
            yield self.create_text_message("Enter a question.")
            return

        try:
            database = open_database(self.runtime.credentials)
        except SetupError:
            logger.warning("schemagate could not open the database")
            yield self.create_text_message(
                "The database is not available. Ask the app's owner to check the schemagate settings."
            )
            return

        found = select(
            database,
            question[:4000],
            whole_number(tool_parameters.get("top_k"), default=6, highest=30),
            caller(tool_parameters.get("roles")),
        )
        tables = list(found.table_names)
        yield self.create_text_message(found.prompt_fragment() if tables else NOTHING_FOUND)
        yield self.create_variable_message("tables", tables)
        yield self.create_variable_message("table_count", len(tables))

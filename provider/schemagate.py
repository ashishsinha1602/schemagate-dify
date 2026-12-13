from typing import Any

from dify_plugin import ToolProvider
from dify_plugin.errors.tool import ToolProviderCredentialValidationError

from database import SetupError, open_database


class SchemagateProvider(ToolProvider):
    def _validate_credentials(self, credentials: dict[str, Any]) -> None:
        """Connect, read the table list, and apply the restrictions once."""
        try:
            open_database(credentials, fresh=True)
        except SetupError as error:
            raise ToolProviderCredentialValidationError(str(error)) from None

"""Public error categories. Diagnostics are intentionally bounded and machine actionable."""

from typing import Any

RULES = {
    "INVALID_ARGUMENT": (2, "correct_arguments", "Check the request against the command schema."),
    "INVALID_QUERY": (2, "edit_query", "Check query syntax and scope."),
    "OUTPUT_TOO_SMALL": (2, "increase_budget", "Raise max_bytes or request fewer fields."),
    "CURSOR_MISMATCH": (2, "restart_pagination", "Start again without the cursor."),
    "SNAPSHOT_MISSING": (3, "install_snapshot", "Install the requested catalog with confpapers sync."),
    "CONTRACT_UNSUPPORTED": (3, "check_version", "Check the data and software versions."),
    "SNAPSHOT_WITHDRAWN": (3, "replace_snapshot", "The selected release has been withdrawn."),
    "NOT_FOUND": (4, "check_identifier", "The identifier is absent from this snapshot."),
    "AMBIGUOUS_ID": (4, "select_candidate", "Use a unique paper ID."),
    "PARTIAL_LOOKUP": (4, "inspect_items", "Inspect the status at each position."),
    "INTEGRITY_FAILED": (5, "verify_snapshot", "The catalog failed integrity validation."),
    "DATA_INCOMPLETE": (5, "verify_snapshot", "A required catalog block is missing."),
    "IO_ERROR": (5, "check_storage", "Check storage, file permissions and destination."),
    "UNEXPECTED": (7, "report_issue", "Unexpected error. Report the diagnostic ID."),
    "INTERRUPTED": (130, "retry", "Interrupted."),
}


_QUERY_HINTS = {
    "unknown_filter": (
        "Remove the filter named in details.field and request that field in facets. "
        "Use an exact label from the returned counts."
    ),
    "unknown_edition": "Choose an edition key listed by confpapers status.",
    "empty_scope": (
        "No installed edition matches all venue, year and edition filters. "
        "Check the available combinations with confpapers status."
    ),
}


class CatalogError(Exception):
    def __init__(self, code: str = "INVALID_ARGUMENT", **details: Any) -> None:
        self.code = code
        self.exit_code, self.action, message = RULES[code]
        if code == "INVALID_QUERY" and isinstance(details.get("reason"), str):
            message = _QUERY_HINTS.get(details["reason"], message)
        self.details = details
        super().__init__(message)

    def as_dict(self) -> dict[str, Any]:
        err: dict[str, Any] = dict(code=self.code, message=str(self), action=self.action)
        if self.details:
            err["details"] = self.details
        return err


class InvalidQuery(CatalogError):
    def __init__(self, reason: str = "syntax", **details: Any) -> None:
        super().__init__("INVALID_QUERY", reason=reason, **details)


class IntegrityError(CatalogError):
    def __init__(self, role: str = "manifest", **details: Any) -> None:
        super().__init__("INTEGRITY_FAILED", role=role, **details)


class NotFound(CatalogError):
    def __init__(self) -> None:
        super().__init__("NOT_FOUND")

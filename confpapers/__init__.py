"""Offline, snapshot-bound discovery of AI conference papers."""

from .catalog import Catalog, Page, Record
from .errors import CatalogError, IntegrityError, InvalidQuery, NotFound
from .install import sync
from .query import Query

__version__ = "2026.12.1rc2"
__all__ = [
    "Catalog",
    "Page",
    "Record",
    "sync",
    "CatalogError",
    "IntegrityError",
    "InvalidQuery",
    "NotFound",
    "Query",
]

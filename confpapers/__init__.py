"""Offline, snapshot-bound discovery of AI conference papers."""

from .catalog import Catalog
from .errors import CatalogError, IntegrityError, InvalidQuery, NotFound
from .install import sync
from .pagination import Page, Record
from .query import Query

__version__ = "2026.12.1rc4"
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

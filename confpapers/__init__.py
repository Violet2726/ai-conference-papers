"""Offline, snapshot-bound discovery of AI conference papers."""

from paperdata.errors import CatalogError, IntegrityError, InvalidQuery, NotFound

from .catalog import Catalog
from .install import sync
from .pagination import Page, Record
from .query import Query

__version__ = "2026.12.31"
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

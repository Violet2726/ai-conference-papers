"""confpapers: main-conference papers from eleven CCF-A venues.

>>> import confpapers
>>> papers = confpapers.load("ACM MM", 2025)
>>> hits = confpapers.search("image retrieval", venue=["CVPR", "SIGIR"], year="2024-2026", limit=10)

Standard library only. Inside a checkout the data is read from ``data/``;
elsewhere it is downloaded from GitHub on first use (see ``dataset.remote_base``).
"""
from .dataset import FIELDS, VENUES, data_files, get, iter_papers, load, manifest
from .index import facets, search

__version__ = "2026.12.0"
__all__ = ["FIELDS", "VENUES", "data_files", "facets", "get", "iter_papers", "load", "manifest", "search"]

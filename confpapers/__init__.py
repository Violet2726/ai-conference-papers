"""confpapers: main-conference papers of ACL, AAAI, ICML, NeurIPS and ICLR.

>>> import confpapers
>>> papers = confpapers.load("ICLR", 2025)                 # list of dicts
>>> hits = confpapers.search("tool use agents", venue="ACL", year="2024-2026", limit=10)

Standard library only. Inside a checkout the data is read from ``data/``;
elsewhere it is downloaded from GitHub on first use (see ``dataset.remote_base``).
"""
from .dataset import FIELDS, VENUES, data_files, get, iter_papers, load, manifest
from .index import facets, search

__version__ = "2026.10.0"
__all__ = ["FIELDS", "VENUES", "data_files", "facets", "get", "iter_papers", "load", "manifest", "search"]

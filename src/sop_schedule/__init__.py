"""SOP scheduled trigger engine (ticket 2538).

Public surface kept small on purpose: the API module wires FastAPI routes,
the scheduler module owns one scheduling tick, the registry module owns the
server-side named query allow-list.
"""

__all__ = ["__version__"]

__version__ = "0.1.0"

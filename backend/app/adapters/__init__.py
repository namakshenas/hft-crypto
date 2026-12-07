"""Adapter registry: local exchange name (from .env) -> adapter class."""
from __future__ import annotations

import logging

import httpx

from ..config import Settings
from .base import BaseAdapter, Quote, Trade
from .bitpin import BitpinAdapter
from .nobitex import NobitexAdapter
from .tabdeal import TabdealAdapter
from .wallex import WallexAdapter

log = logging.getLogger(__name__)

LOCAL_ADAPTERS: dict[str, type[BaseAdapter]] = {
    "nobitex": NobitexAdapter,
    "wallex": WallexAdapter,
    "bitpin": BitpinAdapter,
    "tabdeal": TabdealAdapter,
}


def build_adapters(settings: Settings, client: httpx.AsyncClient) -> list[BaseAdapter]:
    """Adapters for the exchanges named in .env. Unknown names are logged and skipped."""
    out: list[BaseAdapter] = []
    for name in settings.local_exchanges:
        cls = LOCAL_ADAPTERS.get(name)
        if cls is None:
            log.warning("No adapter for local exchange %r: skipped", name)
            continue
        out.append(cls(name, settings, client))
    return out


def available_local_exchanges(settings: Settings) -> list[str]:
    return [n for n in settings.local_exchanges if n in LOCAL_ADAPTERS]


__all__ = ["Quote", "Trade", "BaseAdapter", "build_adapters", "available_local_exchanges"]

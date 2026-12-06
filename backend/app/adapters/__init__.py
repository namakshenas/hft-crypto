"""Adapter registry: exchange name (from .env) -> adapter class."""
from __future__ import annotations

import logging

import ccxt
import httpx

from ..config import Settings
from .base import BaseAdapter, Quote
from .bitpin import BitpinAdapter
from .international import CcxtAdapter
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


def build_adapters(settings: Settings, client: httpx.AsyncClient) -> tuple[list[BaseAdapter], list[BaseAdapter]]:
    """Adapters for the exchanges named in .env. Unknown names are logged and skipped."""
    locals_: list[BaseAdapter] = []
    for name in settings.local_exchanges:
        cls = LOCAL_ADAPTERS.get(name)
        if cls is None:
            log.warning("No adapter for local exchange %r: skipped", name)
            continue
        locals_.append(cls(name, settings, client))

    intls: list[BaseAdapter] = []
    for name in settings.international_exchanges:
        if name not in ccxt.exchanges:
            log.warning("No adapter for international exchange %r (not a ccxt id): skipped", name)
            continue
        intls.append(CcxtAdapter(name, settings, client))
    return locals_, intls


def available_local_exchanges(settings: Settings) -> list[str]:
    return [n for n in settings.local_exchanges if n in LOCAL_ADAPTERS]


def available_international_exchanges(settings: Settings) -> list[str]:
    return [n for n in settings.international_exchanges if n in ccxt.exchanges]


__all__ = ["Quote", "BaseAdapter", "build_adapters", "available_local_exchanges", "available_international_exchanges"]

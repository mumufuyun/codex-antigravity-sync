"""Registry of built-in cross-agent sync adapters."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

from .antigravity import AntigravityAdapter
from .base import BaseAdapter
from .codex import CodexAdapter
from .dsh import DeepSeekHarnessAdapter
from .kimi import KimiCodeAdapter

BUILTIN_ADAPTERS: List[BaseAdapter] = [
    AntigravityAdapter(),
    CodexAdapter(),
    KimiCodeAdapter(),
    DeepSeekHarnessAdapter(),
]

ADAPTER_BY_KEY: Dict[str, BaseAdapter] = {}
for _adapter in BUILTIN_ADAPTERS:
    ADAPTER_BY_KEY[_adapter.name] = _adapter
    for _alias in _adapter.aliases:
        ADAPTER_BY_KEY[_alias] = _adapter


def get_adapter(name: str) -> Optional[BaseAdapter]:
    return ADAPTER_BY_KEY.get(name.strip().lower())


def detect_installed_adapters(home: Path) -> List[BaseAdapter]:
    return [a for a in BUILTIN_ADAPTERS if a.is_installed(home)]


def resolve_adapters(spec: Optional[str], home: Path) -> List[BaseAdapter]:
    """Resolve `--agents` CLI flag: None/'auto' -> auto-detect; 'all' -> all built-ins; else comma list."""
    if not spec or spec.strip().lower() == "auto":
        detected = detect_installed_adapters(home)
        return detected if detected else list(BUILTIN_ADAPTERS)
    if spec.strip().lower() == "all":
        return list(BUILTIN_ADAPTERS)

    chosen: List[BaseAdapter] = []
    seen = set()
    for part in spec.split(","):
        key = part.strip().lower()
        if not key:
            continue
        adapter = get_adapter(key)
        if not adapter:
            valid = ", ".join(a.name for a in BUILTIN_ADAPTERS)
            raise ValueError(f"Unknown agent adapter {part!r}. Built-in adapters: {valid}")
        if adapter.name not in seen:
            seen.add(adapter.name)
            chosen.append(adapter)
    return chosen

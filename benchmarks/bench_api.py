#!/usr/bin/env python3
"""Plugin contract for SpadeScript BenchCompare suites."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

SourceGen = Callable[[int], str]
VerifyHook = Callable[[Path, Callable[..., object]], tuple[bool, str]]


@dataclass
class BenchmarkSuite:
    name: str
    description: str
    category: str = "cross-lang"  # "cross-lang" or "spadescript"
    scales: dict[str, int] = field(default_factory=lambda: {"quick": 100, "default": 500, "heavy": 1500})
    unit_label: str = "N"
    spade: SourceGen | None = None
    python: SourceGen | None = None
    c: SourceGen | None = None
    rust: SourceGen | None = None
    node: SourceGen | None = None
    verify: VerifyHook | None = None
    notes: str = ""
    source_file: str = ""

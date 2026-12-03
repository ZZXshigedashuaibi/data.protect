from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class TextBlock:
    id: str
    text: str
    source: str
    page: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    scope_id: str | None = None
    confidence: float | None = None


@dataclass
class Entity:
    type: str
    text: str
    block_id: str
    start: int
    end: int
    source: str
    page: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    confidence: float = 1.0


@dataclass
class ParsedDocument:
    path: Path
    kind: str
    blocks: list[TextBlock]
    page_count: int = 1
    warnings: list[str] = field(default_factory=list)


@dataclass
class RiskItem:
    scope_id: str
    level: str
    score: int
    entity_types: list[str]
    evidence: list[str]
    reason: str
    page: int | None = None


@dataclass
class RiskAssessment:
    level: str
    score: int
    items: list[RiskItem]
    counts: dict[str, int]


def serialize(value: Any) -> Any:
    if hasattr(value, "__dataclass_fields__"):
        return {key: serialize(item) for key, item in asdict(value).items()}
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {key: serialize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [serialize(item) for item in value]
    return value


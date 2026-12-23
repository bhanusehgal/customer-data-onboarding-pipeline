"""The Issue type shared by transforms, identity resolution and validation rules."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Issue:
    rule_id: str
    severity: str  # error | warn
    field: str | None
    reason: str
    suggested_fix: dict[str, Any] | None = None
    context: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

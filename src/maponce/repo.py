"""Object repository: load/save the YAML page-object model with provenance."""
from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

SCHEMA_VERSION = 1


@dataclass
class ObjectSpec:
    """One UI element the automation can target."""
    key: str
    role: str = ""            # accessible role hint (textbox, button, link, ...)
    name: str = ""            # accessible name / label hint
    tag: str = ""             # expected html tag
    selectors: list[str] = field(default_factory=list)  # ordered ladder, most stable first
    text_hint: str = ""       # fuzzy/regex rung
    provenance: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "name": self.name,
            "tag": self.tag,
            "selectors": list(self.selectors),
            "text_hint": self.text_hint,
            "provenance": self.provenance,
        }

    @classmethod
    def from_dict(cls, key: str, d: dict[str, Any]) -> "ObjectSpec":
        return cls(
            key=key,
            role=d.get("role", ""),
            name=d.get("name", ""),
            tag=d.get("tag", ""),
            selectors=list(d.get("selectors", [])),
            text_hint=d.get("text_hint", ""),
            provenance=dict(d.get("provenance", {})),
        )


@dataclass
class Repo:
    path: Path
    base_url: str = ""
    objects: dict[str, ObjectSpec] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.path = Path(self.path)  # accept str or Path from any caller

    @classmethod
    def load(cls, path: str | Path) -> "Repo":
        p = Path(path)
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        repo = cls(path=p, base_url=data.get("base_url", ""))
        for key, d in (data.get("objects") or {}).items():
            repo.objects[key] = ObjectSpec.from_dict(key, d)
        return repo

    def save(self) -> None:
        data = {
            "version": SCHEMA_VERSION,
            "base_url": self.base_url,
            "objects": {k: o.to_dict() for k, o in sorted(self.objects.items())},
        }
        self.path.write_text(
            yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )

    def record_heal(self, key: str, rung: str, new_selector: str | None) -> None:
        """Promote a healed selector and keep an audit trail on the object."""
        spec = self.objects[key]
        stamp = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        if new_selector and new_selector not in spec.selectors:
            spec.selectors.insert(0, new_selector)
        heals = spec.provenance.setdefault("heals", [])
        heals.append({"at": stamp, "rung": rung, "selector": new_selector})
        spec.provenance["last_verified"] = stamp

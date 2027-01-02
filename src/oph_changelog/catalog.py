"""Decode the versioned public files once for both compilation and verification."""

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .models import (
    Artifact,
    Assertion,
    Entity,
    EvidenceItem,
    FeeRecord,
    FormulaNotes,
    PolicyEvent,
    SourceFreshness,
)
from .publication import read_topics, read_workflows

_TABLES = {
    "ontology/entities.jsonl": (Entity, "entity_id"),
    "events/events.jsonl": (PolicyEvent, "event_id"),
    "events/artifacts.jsonl": (Artifact, "artifact_id"),
    "evidence/items.jsonl": (EvidenceItem, "evidence_id"),
    "assertions/rules.jsonl": (Assertion, "assertion_id"),
    "events/sources.jsonl": (SourceFreshness, "source_id"),
}


def _index(path, model, key):
    result = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            row = model.model_validate_json(line)
        except ValueError as exc:
            raise ValueError(f"{path}:{number} {exc}") from exc
        id_ = getattr(row, key)
        if id_ in result:
            raise ValueError(f"duplicate {key}: {id_}")
        result[id_] = row
    return result


def read_hira_fee_codes(data: Path = Path("data")) -> set[str]:
    """Read the two public code sources independently of topic drafts and DRG schedules."""
    def rows(path):
        return _index(data / path, *_TABLES[path]).values()

    codes = {
        code
        for item in rows("evidence/items.jsonl")
        for code in (item.structured_payload.edi_act_code, item.structured_payload.edi_fee_code)
        if code
    }
    codes.update(
        code
        for entity in rows("ontology/entities.jsonl")
        if entity.entity_type == "procedure"
        for key, code in entity.external_ids.items()
        if key.startswith("edi_") or key == "hira_procedure_code"
    )
    return codes


def _fees(path):
    with path.open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            for key, value in row.items():
                if value == "":
                    row[key] = None
                elif FeeRecord.model_fields[key].annotation is int:
                    row[key] = int(value)
            yield FeeRecord.model_validate_json(json.dumps(row))


@dataclass
class Catalog:
    entities: dict[str, Entity]
    events: dict[str, PolicyEvent]
    artifacts: dict[str, Artifact]
    evidence: dict[str, EvidenceItem]
    assertions: dict[str, Assertion]
    sources: dict[str, SourceFreshness]
    fees: list[FeeRecord]
    assumptions: FormulaNotes
    topics: list[dict] = field(default_factory=list)
    workflows: list[dict] = field(default_factory=list)
    titles: dict[str, str] = field(default_factory=dict)

    @classmethod
    def read(cls, data: Path = Path("data")):
        unexpected = (
            {p.relative_to(data).as_posix() for p in data.rglob("*") if p.is_file()}
            - _TABLES.keys()
            - {"fees/drg.csv", "fees/assumptions.yaml", "AGENTS.md"}
        )
        if unexpected:
            raise ValueError(f"unvalidated data files: {sorted(unexpected)}")
        result = cls(
            *(_index(data / path, *config) for path, config in _TABLES.items()),
            list(_fees(data / "fees/drg.csv")),
            FormulaNotes.model_validate(
                yaml.safe_load((data / "fees/assumptions.yaml").read_text())
            ),
        )
        result.titles = yaml.safe_load(
            (data.parent / "content/events.yaml").read_text()
        )
        if result.titles.keys() != result.events.keys() or not all(
            isinstance(s, str) and s.strip() for s in result.titles.values()
        ):
            raise ValueError("missing or orphaned event headline")
        result.topics = read_topics(data.parent / "content" / "topics", result)
        result.workflows = read_workflows(data.parent / "content" / "workflows", result)
        return result

"""Validate the Korean reference and export only public, date-selectable records."""

import json
import re
from datetime import date
from pathlib import Path
from typing import get_args

import yaml
from pydantic import Field

from .models import Record, Specialty, Text


class Topic(Record):
    subspecialty: Specialty
    topic_id: Text
    entity_ids: list[Text] = Field(min_length=1)
    as_of: date
    title_ko: Text
    summary_ko: Text


class WorkflowDoc(Record):
    workflow_id: Text
    entity_id: Text
    related_subspecialties: list[Specialty] = Field(min_length=1)
    as_of: date
    title_ko: Text
    summary_ko: Text


def read_topics(folder: Path, catalog):
    topics = {}
    for path in sorted(folder.glob("*.md")):
        raw = path.read_text()
        if not raw.startswith("---\n"):
            raise ValueError(f"missing frontmatter: {path}")
        header, _, body = raw[4:].partition("\n---\n")
        topic = Topic.model_validate(yaml.safe_load(header))
        key = topic.subspecialty
        if key in topics or topic.topic_id != key.replace("_", "-") or not body.strip():
            raise ValueError(f"duplicate or incomplete topic: {path}")
        if not set(topic.entity_ids) <= catalog.entities.keys():
            raise ValueError(
                f"unknown topic entity: {set(topic.entity_ids) - catalog.entities.keys()}"
            )
        rules = [
            r
            for r in catalog.assertions.values()
            if r.subject_entity_id in topic.entity_ids
            and r.indication_entity_id in topic.entity_ids
        ]
        cited = set()
        for ref in re.findall(r"\{\{([^{}]+)\}\}", body):
            rule_id, separator, evidence_id = ref.partition("#")
            if separator:
                rule = catalog.assertions.get(rule_id)
                if not rule or evidence_id not in (
                    *rule.supporting_evidence_ids,
                    *rule.linked_precedent_ids,
                ):
                    raise ValueError(f"invalid topic citations: {key} {ref}")
            cited.add(rule_id)
        for paragraph in body.strip().split("\n\n"):
            if not paragraph.startswith("## ") and "{{" not in paragraph:
                raise ValueError(f"missing paragraph citation: {key}")
        missing = cited - {r.assertion_id for r in rules}
        active = {
            r.assertion_id
            for r in rules
            if r.valid_from <= topic.as_of <= (r.valid_to or date.max)
        }
        if active - cited:
            raise ValueError(f"uncited active records: {key} {active - cited}")
        if missing or not cited:
            raise ValueError(f"invalid topic citations: {key} {missing}")
        if not any(r.status == "verified" and r.assertion_id in active for r in rules):
            raise ValueError(f"no verified baseline: {key}")
        if re.search(r"<[a-zA-Z!/]|\[|https?://", body):
            raise ValueError(
                f"use evidence links, not raw HTML or external embeds: {key}"
            )
        topics[key] = dict(
            topic.model_dump(mode="json"),
            body=body.strip(),
            assertion_ids=[r.assertion_id for r in rules],
        )
    if (
        set(topics) != set(get_args(Specialty))
        or len({t["as_of"] for t in topics.values()}) != 1
    ):
        raise ValueError("incomplete nine-specialty baseline")
    return [topics[k] for k in get_args(Specialty)]


def read_workflows(folder: Path, catalog):
    if not folder.exists():
        return []
    paths = sorted(folder.glob("*.md"))
    if not paths:
        return []
    workflows = {}
    for path in paths:
        raw = path.read_text(encoding="utf-8")
        if not raw.startswith("---\n"):
            raise ValueError(f"missing frontmatter: {path}")
        header, sep, body = raw[4:].partition("\n---\n")
        if not sep or not body.strip():
            raise ValueError(f"incomplete workflow document: {path}")
        wf = WorkflowDoc.model_validate(yaml.safe_load(header))
        key = wf.workflow_id
        if key in workflows:
            raise ValueError(f"duplicate workflow: {key}")
        entity = catalog.entities.get(wf.entity_id)
        if not entity or entity.entity_type != "workflow":
            raise ValueError(f"unknown or non-workflow entity: {wf.entity_id}")
        rules = [
            r
            for r in catalog.assertions.values()
            if r.subject_entity_id == wf.entity_id
        ]
        cited = set()
        for ref in re.findall(r"\{\{([^{}]+)\}\}", body):
            rule_id, separator, evidence_id = ref.partition("#")
            if separator:
                rule = catalog.assertions.get(rule_id)
                if not rule or evidence_id not in (
                    *rule.supporting_evidence_ids,
                    *rule.linked_precedent_ids,
                ):
                    raise ValueError(f"invalid workflow citations: {key} {ref}")
            cited.add(rule_id)
        for paragraph in body.strip().split("\n\n"):
            if not paragraph.startswith("## ") and "{{" not in paragraph:
                raise ValueError(f"missing paragraph citation: {key}")
        allowed = {
            r.assertion_id
            for r in rules
            if (
                r.valid_from <= wf.as_of <= (r.valid_to or date.max)
                or r.observed_at <= wf.as_of
            )
        }
        missing = cited - allowed
        active = {
            r.assertion_id
            for r in rules
            if r.valid_from <= wf.as_of <= (r.valid_to or date.max)
        }
        if active - cited:
            raise ValueError(f"uncited active workflow records: {key} {active - cited}")
        if missing or not cited:
            raise ValueError(f"invalid workflow citations: {key} {missing}")
        if not any(
            r.status == "verified"
            and (r.assertion_id in active or r.assertion_id in cited)
            for r in rules
        ):
            raise ValueError(f"no verified workflow baseline: {key}")
        if re.search(r"<[a-zA-Z!/]|\[|https?://", body):
            raise ValueError(
                f"use evidence links, not raw HTML or external embeds: {key}"
            )
        workflows[key] = dict(
            wf.model_dump(mode="json"),
            body=body.strip(),
            assertion_ids=[r.assertion_id for r in rules],
        )
    return [workflows[k] for k in sorted(workflows)]


def _drg_points(catalog):
    """Keep notice points separate from the payer totals in HIRA daily tables."""
    for rule in catalog.assertions.values():
        for key in rule.supporting_evidence_ids:
            evidence = catalog.evidence[key]
            points = evidence.structured_payload.drg_base_points
            if not points:
                continue
            for code, tiers in points.items():
                for tier, value in tiers.items():
                    yield {
                        "code": code,
                        "facility_tier": tier,
                        "effective_from": rule.valid_from.isoformat(),
                        "effective_to": rule.valid_to and rule.valid_to.isoformat(),
                        "observed_at": rule.observed_at.isoformat(),
                        "base_points": value,
                        "artifact_id": evidence.artifact_id,
                        "points_locator": f"{evidence.clause_path} / {code} / {tier}",
                    }


def event_specialties(c):
    """Only citations in a topic's or workflow's crosswalk link an event to that specialty."""
    result = {event_id: set() for event_id in c.events}
    for t in c.topics:
        for key in c.assertions.keys() & set(t["assertion_ids"]):
            rule = c.assertions[key]
            files = set(rule.checked_artifact_ids)
            for item in rule.supporting_evidence_ids + rule.linked_precedent_ids:
                files.add(c.evidence[item].artifact_id)
            for file in files:
                result[c.artifacts[file].event_id].add(t["subspecialty"])
    for wf in c.workflows:
        for key in c.assertions.keys() & set(wf["assertion_ids"]):
            rule = c.assertions[key]
            files = set(rule.checked_artifact_ids)
            for item in rule.supporting_evidence_ids + rule.linked_precedent_ids:
                files.add(c.evidence[item].artifact_id)
            for file in files:
                for sub in wf["related_subspecialties"]:
                    result[c.artifacts[file].event_id].add(sub)
    return {key: sorted(values) for key, values in result.items()}


def export_web(folder, db, c):
    folder.mkdir()

    def write(name, value):
        (folder / name).write_text(
            json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n"
        )

    def records(collection):
        return {
            key: record.model_dump(mode="json", exclude_none=True)
            for key, record in collection.items()
        }

    specialties = dict(db.execute("SELECT event_id,subspecialties FROM events"))
    flags = dict(db.execute("SELECT assertion_id,gap_flags FROM assertions"))
    rules = records(c.assertions)
    for key, row in rules.items():
        row["gap_flags"] = json.loads(flags[key])
    write(
        "reference.json",
        {
            "topics": c.topics,
            "workflows": c.workflows,
            "entities": records(c.entities),
            "events": {
                key: event
                | {"title_ko": c.titles[key], "subspecialties": json.loads(specialties[key])}
                for key, event in records(c.events).items()
            },
            "artifacts": records(c.artifacts),
            "evidence": records(c.evidence),
            "assertions": rules,
            "sources": records(c.sources),
        },
    )
    cursor = db.execute(
        "SELECT * FROM fees ORDER BY code,stay_days,total_krw DESC"
    )
    columns = [r[0] for r in cursor.description]
    write(
        "fees.json",
        {
            "rows": [dict(zip(columns, row, strict=True)) for row in cursor],
            "points": list(_drg_points(c)),
            "assumptions": c.assumptions.model_dump(),
        },
    )

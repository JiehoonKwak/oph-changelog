"""Ephemeral, one-way local join. The sole file-backed database opens read-only."""

import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import yaml

from .compile_db import DB, as_of


def personal_query(personal_dir: Path, day: date, *, database: Path = DB, **filters):
    root = personal_dir.resolve(strict=True)
    if (
        not root.is_dir()
        or root.is_relative_to(Path.cwd().resolve())
        or root.is_relative_to(database.resolve().parent)
    ):
        raise ValueError("expected an external notes directory")
    with closing(sqlite3.connect(":memory:", uri=True)) as db:
        db.execute(
            "ATTACH DATABASE ? AS public", (database.resolve().as_uri() + "?mode=ro",)
        )
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("CREATE TABLE notes(entity_id TEXT,path TEXT,body TEXT)")
        db.execute("CREATE INDEX by_entity ON notes(entity_id)")
        ids = {row[0] for row in db.execute("SELECT entity_id FROM public.entities")}
        skip_dirs = {".git", ".agents", "synced", "templates", "node_modules", ".venv"}
        skip_root_docs = {"README.md", "VISION.md", "AGENTS.md", "STATE.md", "CHANGELOG.md"}
        for path in sorted(root.rglob("*.md")):
            rel = path.relative_to(root)
            if skip_dirs.intersection(rel.parts) or (
                len(rel.parts) == 1 and rel.name in skip_root_docs
            ):
                continue
            if not path.resolve().is_relative_to(root):
                raise ValueError("note outside selected directory")
            raw = path.read_text(encoding="utf-8")
            if not raw.startswith("---\n"):
                continue
            header, sep, body = raw[4:].partition("\n---\n")
            metadata = yaml.safe_load(header)
            if (
                not sep
                or not isinstance(metadata, dict)
                or ("entity_ids" in metadata and "entity_id" in metadata)
            ):
                raise ValueError(f"invalid note entity: {path.name}")
            if "entity_ids" not in metadata and "entity_id" not in metadata:
                continue
            keys = metadata.get("entity_ids", [metadata.get("entity_id")])
            if (
                not isinstance(keys, list)
                or not keys
                or not all(isinstance(key, str) and key in ids for key in keys)
            ):
                raise ValueError(f"invalid note entity: {path.name}")
            db.executemany(
                "INSERT INTO notes VALUES(?,?,?)",
                [
                    (key, str(path.relative_to(root)), body)
                    for key in dict.fromkeys(keys)
                ],
            )
        result = as_of(db, day, **filters)
        # Reuse the public query's visibility decision, including publication cutoffs.
        ids = {a["subject_entity_id"] for a in result["assertions"]} | {
            f["entity_id"] for f in result["fees"]
        }
        if filters.get("entity_id"):
            ids = {filters["entity_id"]}
        elif filters.get("indication"):
            ids.add(filters["indication"])
        else:
            ids = None
        rows = db.execute(
            """SELECT n.entity_id,e.ko,n.path,n.body FROM notes n
            JOIN public.entities e USING(entity_id) ORDER BY n.path"""
        )
        result["notes"] = [
            {"entity_id": key, "ko": ko, "path": path, "body": body}
            for key, ko, path, body in rows
            if ids is None or key in ids
        ]
        return result

import copy
import os
from dataclasses import replace
from pathlib import Path

import pytest

from oph_changelog.catalog import Catalog
from oph_changelog.compile_db import compile_db

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def _base_catalog():
    return Catalog.read(ROOT / "data")


@pytest.fixture
def catalog(_base_catalog):
    return copy.deepcopy(_base_catalog)


@pytest.fixture
def clean_catalog(catalog):
    """Copy of catalog with every source healthy, for synthetic baseline tests."""
    return replace(
        catalog,
        sources={
            sid: src.model_copy(
                update={"status": "ok", "last_attempt_at": src.last_success_at}
            )
            for sid, src in catalog.sources.items()
        },
    )


@pytest.fixture(scope="session")
def snapshot(tmp_path_factory):
    target = tmp_path_factory.mktemp("public") / "build" / "oph-changelog.db"
    env_baseline = os.environ.get("OPH_BASELINE_DB", "").strip()
    if env_baseline:
        baseline = Path(env_baseline)
    elif (ROOT / "build" / "oph-changelog.db").exists():
        baseline = ROOT / "build" / "oph-changelog.db"
    else:
        baseline = None
    compile_db(Catalog.read(ROOT / "data"), target, baseline=baseline)
    return target

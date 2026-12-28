from pathlib import Path

import pytest

from oph_changelog.catalog import Catalog
from oph_changelog.compile_db import compile_db

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def catalog():
    return Catalog.read(ROOT / "data")


@pytest.fixture(scope="session")
def snapshot(tmp_path_factory):
    target = tmp_path_factory.mktemp("public") / "build" / "oph-changelog.db"
    compile_db(Catalog.read(ROOT / "data"), target)
    return target

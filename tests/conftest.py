"""Seed isolated test runtimes from one clean build; cold-start coverage uses the real builder."""

import shutil
from pathlib import Path

import pytest

from db.build_db import DATA, build


@pytest.fixture(scope="session")
def clean_pack(tmp_path_factory):
    path = tmp_path_factory.mktemp("seed-db") / "hdt.sqlite"
    build(data_dir=DATA, db_path=path)
    return path


@pytest.fixture(autouse=True)
def isolated_runtime(request, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("HDT_REQUIRE_POSTGRES", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "")
    if request.node.path.name == "test_release_state.py":
        return

    def seed(data_dir, db_path):
        if Path(data_dir).resolve() != DATA.resolve():
            return build(data_dir=data_dir, db_path=db_path)
        shutil.copyfile(request.getfixturevalue("clean_pack"), db_path)

    monkeypatch.setattr("hospital_agents.service.build_runtime_database", seed)

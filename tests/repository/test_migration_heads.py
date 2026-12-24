"""The migration chain has exactly one head (no database needed)."""

from __future__ import annotations
from pathlib import Path
from alembic.config import Config
from alembic.script import ScriptDirectory


def test_single_alembic_head():
    root = Path(__file__).resolve().parents[2] / "migrations"
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root))
    heads = ScriptDirectory.from_config(cfg).get_heads()
    assert len(heads) == 1 and heads[0] >= "0009"

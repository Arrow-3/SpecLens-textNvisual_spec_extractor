"""Shared pytest fixtures for SpecLens tests."""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List

import pytest

# Make scripts/ importable so tests can import phase5_evaluate.
# This runs before any test module is collected.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))


@dataclass
class FakeNode:
    """Mimics llama_index.core.schema.TextNode just enough for tests."""
    text: str

    def get_content(self) -> str:
        return self.text


@dataclass
class FakeNodeWithScore:
    """Mimics llama_index.core.schema.NodeWithScore."""
    node: FakeNode
    score: float = 1.0


def make_nodes(*texts: str) -> List[FakeNodeWithScore]:
    """Build a list of FakeNodeWithScore from plain strings — one per chunk."""
    return [FakeNodeWithScore(FakeNode(t)) for t in texts]


@pytest.fixture
def nodes():
    """Factory fixture: use as `nodes("chunk 1", "chunk 2", ...)`."""
    return make_nodes
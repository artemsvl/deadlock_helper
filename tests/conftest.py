import gzip
import json
from pathlib import Path

import pytest

from deadlock_helper.extract import extract_match
from deadlock_helper.geometry import MapGeometry

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def match_doc() -> dict:
    """Real match 136836838, trimmed to the fields we use, account ids anonymised."""
    return json.loads(gzip.decompress((FIXTURES / "match_136836838.json.gz").read_bytes()))


@pytest.fixture(scope="session")
def geom() -> MapGeometry:
    return MapGeometry.from_asset(json.loads((FIXTURES / "map.json").read_text()))


@pytest.fixture(scope="session")
def tables(match_doc, geom):
    return extract_match(match_doc, geom)

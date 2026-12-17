"""``sdg1531.catalog.SENSORS``' year bounds, held to the real Earth Engine catalogue.

``SensorInfo.first_year``/``last_year`` are hand-typed external facts (see
``catalog.py``'s module docstring): nothing in this repository can derive them,
so they are exactly the kind of roster this project distrusts when it is only
checked against itself. This file is the check against reality -- it asks each
real collection for the year of its own first and last image and asserts the
constant still matches.

The live check is marked ``network``, so the PR gate (``pytest -m "not network"``)
never selects it and the nightly workflow (``pytest -m network``) is the only thing
that runs it; the round-trip cost (eleven ``getInfo()`` calls, two of them -- Sentinel 2
and every Landsat collection -- against tens of millions of scenes) is real and is
not something a PR should pay.

**Two different claims for two different kinds of bound.** A retired mission's
last image will never move, so ``Landsat 4``, ``Landsat 5``, ``Landsat 7`` and
``Terra NPP`` (USGS-deprecated, receiving no further data -- see catalog.py) get
an EXACT match on both ends. Every other sensor here is still being ingested, so
pinning an exact ``last_year`` would go stale on its own the next time a scene
lands; ``last_year=None`` instead claims "still active", and what is checked is
that claim itself -- the real collection's latest image must be recent, or the
sensor has quietly gone dark and the roster is lying about it. ``first_year`` is
checked exactly for every sensor: a mission's launch date does not move either
way.
"""

from __future__ import annotations

import datetime
import json
import os
from collections.abc import Mapping
from pathlib import Path

import ee
import pytest

from sdg1531.catalog import SENSORS, SensorInfo

# A sensor marked `last_year=None` must have produced an image within this many
# years of today, or the "still active" claim is unverified rather than true.
# Wide enough to tolerate a slow-processing pipeline (Landsat 7's own archive
# lags real time by months), tight enough that a mission going dark for good is
# still caught well before the roster becomes a year stale.
_STILL_ACTIVE_WITHIN_YEARS = 2

# The first calendar year `_real_year_bounds` looks at. It must precede every
# real first_year (Landsat 4's 1982 is the earliest in SENSORS) with room to
# spare, so a first_year typed too late is still caught by an earlier image.
_SCAN_FROM_YEAR = 1970


def _initialize() -> None:
    """``ee.Initialize`` from the ambient credential.

    Copied from ``test_network_smoke.py``'s helper of the same name rather than
    imported: the two files' failure modes are independent (this one must keep
    raising even if the smoke test's credential handling ever changes), which is
    the same reasoning ``sdg1531.validate``'s own ``_clamp_cci`` gives for not
    importing ``resolve``'s copy.

    A missing credential RAISES rather than skipping, for the same reason: a skip
    in the only job that runs this file is indistinguishable from a pass.
    """
    token = os.environ.get("EARTHENGINE_TOKEN")
    credentials = Path.home() / ".config" / "earthengine" / "credentials"
    if token and not credentials.exists():
        credentials.parent.mkdir(parents=True, exist_ok=True)
        credentials.write_text(token)
    if not token and not credentials.exists():
        raise RuntimeError(
            "no Earth Engine credential: set the EARTHENGINE_TOKEN repository secret, "
            f"or write {credentials}. This file fails rather than skipping, because "
            "the nightly job is the only thing that runs it."
        )
    key = json.loads(credentials.read_text())
    if key.get("type") == "service_account":
        # `ee.Initialize()` only reads the user-token format from that file; the
        # CI secret is a service-account key, which needs its own credentials.
        ee.Initialize(
            ee.ServiceAccountCredentials(key_file=str(credentials)), project=key["project_id"]
        )
    else:
        ee.Initialize()


def _real_year_bounds(collection_id: str) -> tuple[int, int]:
    """The year of ``collection_id``'s first and last image, by ``system:time_start``.

    Asks, in one ``getInfo()``, whether each calendar year since
    ``_SCAN_FROM_YEAR`` holds any image (``filterDate(...).limit(1).size()``), and
    returns the first and last year that does. Nothing is ordered and an unsorted
    ``limit(1)`` needs only one match, so it stays cheap on the largest
    collection: about 2 s for Sentinel 2, where the sorted query below ran for
    13 minutes and then failed.

    Asking for the extreme image directly does not scale: both a full ``sort()``
    and ``limit(1, "system:time_start", ascending)`` order every scene, and over
    Sentinel 2 both exceed Earth Engine's compute budget (``EEException:
    Computation timed out``). The ``limit()`` form held until the nightly of
    2026-12-14 and has timed out every night since.
    """
    collection = ee.ImageCollection(collection_id)
    years = range(_SCAN_FROM_YEAR, datetime.datetime.now(tz=datetime.UTC).year + 1)
    counts = ee.List(
        [collection.filterDate(f"{y}-01-01", f"{y + 1}-01-01").limit(1).size() for y in years]
    ).getInfo()
    return _first_and_last_year(collection_id, dict(zip(years, counts, strict=True)))


def _first_and_last_year(collection_id: str, counts: Mapping[int, int]) -> tuple[int, int]:
    """The first and last year in ``counts`` with a non-zero image count."""
    present = [year for year, count in counts.items() if count]
    if not present:
        raise ValueError(f"{collection_id} has no image dated {min(counts)} or later")
    return min(present), max(present)


def _collection_ids(info: SensorInfo) -> tuple[str, ...]:
    """``info.collection_id`` as a tuple, whichever shape it is.

    "Derived VI Landsat" carries a pair (catalog.py's own note on why); every
    other sensor carries one id. Both of the pair are checked against the SAME
    recorded bounds -- confirmed empirically before this file was written: the
    NDVI and EVI composite collections report identical first/last years.
    """
    collection_id = info.collection_id
    return collection_id if isinstance(collection_id, tuple) else (collection_id,)


@pytest.mark.network
@pytest.mark.parametrize("name", list(SENSORS))
def test_sensor_year_bounds_match_the_real_collection(name: str) -> None:
    _initialize()
    info = SENSORS[name]

    for collection_id in _collection_ids(info):
        real_first, real_last = _real_year_bounds(collection_id)

        assert real_first == info.first_year, (
            f"{name} ({collection_id}): recorded first_year={info.first_year}, "
            f"the real collection's earliest image is from {real_first}"
        )

        if info.last_year is not None:
            assert real_last == info.last_year, (
                f"{name} ({collection_id}): recorded last_year={info.last_year}, "
                f"the real collection's latest image is from {real_last}"
            )
        else:
            cutoff = datetime.datetime.now(tz=datetime.UTC).year - _STILL_ACTIVE_WITHIN_YEARS
            assert real_last >= cutoff, (
                f"{name} ({collection_id}) is recorded as still active "
                f"(last_year=None), but its latest image is from {real_last} -- "
                f"more than {_STILL_ACTIVE_WITHIN_YEARS} years ago. The mission may "
                "have been retired; give it a real last_year in sdg1531.catalog."
            )


def test_sensor_bounds_fail_loudly_without_a_credential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The nightly must go red when the secret goes missing, not green and quiet."""
    monkeypatch.delenv("EARTHENGINE_TOKEN", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))

    with pytest.raises(RuntimeError, match="EARTHENGINE_TOKEN"):
        _initialize()


def test_the_bounds_are_the_first_and_last_year_holding_an_image() -> None:
    """Empty years at either end, and gaps inside, do not move a bound."""
    counts = {2013: 0, 2014: 0, 2015: 1, 2016: 0, 2017: 1, 2018: 0}

    assert _first_and_last_year("SOME/COLLECTION", counts) == (2015, 2017)


def test_a_collection_with_no_image_fails_by_name() -> None:
    """An empty answer must name the collection, not fail inside ``min()``."""
    with pytest.raises(ValueError, match="SOME/COLLECTION"):
        _first_and_last_year("SOME/COLLECTION", {2014: 0, 2015: 0})

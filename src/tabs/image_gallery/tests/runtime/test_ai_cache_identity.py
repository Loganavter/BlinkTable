"""The AI disk cache must be keyed by the ANALYSIS configuration, not just the file.

The bug (queue id ``task-gallery-ai-cache-backend-key-2026-10-20``):
``services/ai_cache.py`` keyed entries on ``cache_key_for(path, mtime_ns)`` only,
so after switching model / base_url / mode / profile / reasoning effort,
``use_cases/ai_analysis.analyze_item`` served the PREVIOUS backend's scorecard
from disk before it had even read ``AiSettings``.

The contract asserted here:

* one identity helper (``analysis_cache_identity``) derived from ``AiSettings`` +
  the call context, covering model, base_url, mode, active profile's axes,
  reasoning effort and the prompt/schema version;
* a different identity is a MISS (and the same identity still HITs);
* the identity is stored in the payload and validated on load (defence in depth);
* a pre-identity entry is a miss, without a migration attempt or a crash;
* ``api_key`` never reaches the key or the JSON payload;
* the FILE half of the key names the content, not the file slot
  (``content-identity``, 2026-10-27): a rewrite that restored the mtime is a
  MISS instead of the previous bytes' scorecard, and a byte-identical copy under
  another name is a HIT instead of a second paid analysis. An unreadable file
  keeps the old path-keyed form, so "no digest" is never a shared entry.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from tabs.image_gallery.models import AiAnalysisResult
from tabs.image_gallery.services import ai_cache
from tabs.image_gallery.services import content_digest
from tabs.image_gallery.services.ai_settings_store import AiSettings
from tabs.image_gallery.services.metric_profile import MetricProfile
from tabs.image_gallery.services.thumbnail_cache import cache_key_for

PROFILE = ("sharpness", "noise", "exposure", "composition")
#: The ctx profile these tests carry: non-empty, so an analyze MISS is a real
#: request (an empty AI slot is refused by the axes-first guard).
_AI_PROFILE = MetricProfile(axis_ids=PROFILE, mode="camera", source="vlm")


def _settings(**overrides) -> AiSettings:
    base = dict(
        enabled=True,
        base_url="https://openrouter.ai/api/v1",
        api_key="sk-secret-value",
        model="model/A",
        reasoning_effort="auto",
    )
    base.update(overrides)
    return AiSettings(**base)


def _identity(settings=None, **ctx) -> dict:
    """The identity for ``settings`` with the given call context overrides."""
    settings = settings if settings is not None else _settings()
    kwargs = dict(mode="camera", profile=PROFILE, reasoning_effort=None)
    kwargs.update(ctx)
    return ai_cache.analysis_cache_identity(settings, **kwargs)


def _result(description: str = "from A", model: str = "model/A") -> AiAnalysisResult:
    return AiAnalysisResult(
        description=description,
        tags=("sky",),
        model=model,
        analyzed_at_iso="2026-01-01T00:00:00+00:00",
        sharpness=80,
        composition=70,
        reason="Clean.",
    )


def _cache_dir(tmp_path, monkeypatch) -> Path:
    cache = tmp_path / "ai_cache"
    cache.mkdir()
    monkeypatch.setattr(ai_cache, "ai_cache_dir", lambda: cache)
    return cache


# ---------------------------------------------------------------------------
# the user-visible bug: analyze_item served backend A's scorecard to backend B
# ---------------------------------------------------------------------------


def _owner(settings, started: list) -> SimpleNamespace:
    """A minimal analyze-path owner: settings, mode, card refresh, begin seam."""
    return SimpleNamespace(
        state=SimpleNamespace(mode="camera", algorithms_profile=None, ai_profile=_AI_PROFILE, items=[]),
        widget=SimpleNamespace(refresh_card=lambda it: None),
        _judgment_domain="ai",
        _ai_settings_store=SimpleNamespace(load=lambda: settings),
        _begin_analysis=lambda ctx, it: started.append(it),
    )


def test_analyze_item_does_not_serve_another_models_scorecard(tmp_path, monkeypatch) -> None:
    """A cached A scorecard must NOT short-circuit an analysis configured for B."""
    from tabs.image_gallery.use_cases import ai_analysis

    _cache_dir(tmp_path, monkeypatch)
    path = Path("/gallery/frame.png")
    # Cache a real model-A read under model A's identity.
    ai_cache.save_analysis(
        path, 42, _result(), ai_analysis.analysis_identity_for(_owner(_settings(), []))
    )

    started: list = []
    owner_b = _owner(_settings(model="model/B"), started)
    item = SimpleNamespace(path=path, mtime_ns=42, analysis=None)
    owner_b.state.items.append(item)

    ai_analysis.analyze_item(owner_b, item)

    assert item.analysis is None, "backend B was served backend A's cached scorecard"
    assert len(started) == 1, "a different backend must start a real analysis"


def _write_legacy_entry(cache: Path, path: Path, mtime: int, *, description: str) -> Path:
    """An entry as the PRE-FIX cache wrote it: ``<path:mtime>.json``, no identity."""
    legacy = cache / f"{cache_key_for(path, mtime)}.json"
    legacy.write_text(
        json.dumps(
            {
                "description": description,
                "tags": ["sky"],
                "model": "model/A",
                "analyzed_at_iso": "2026-01-01T00:00:00+00:00",
                "sharpness": 80,
                "composition": 70,
                "axes": {"sharpness": 80, "composition": 70},
                "version": ai_cache.AI_CACHE_VERSION,
            }
        ),
        encoding="utf-8",
    )
    return legacy


def test_analyze_item_never_serves_a_pre_identity_entry(tmp_path, monkeypatch) -> None:
    """The user-visible repro: a scorecard cached before the fix keeps short-
    circuiting the analysis, whatever backend is configured now."""
    from tabs.image_gallery.use_cases import ai_analysis

    cache = _cache_dir(tmp_path, monkeypatch)
    path = Path("/gallery/frame.png")
    _write_legacy_entry(cache, path, 42, description="previous backend's read")

    started: list = []
    owner = SimpleNamespace(
        state=SimpleNamespace(mode="camera", algorithms_profile=None, ai_profile=_AI_PROFILE, items=[]),
        widget=SimpleNamespace(refresh_card=lambda it: None),
        _judgment_domain="ai",
        _ai_settings_store=SimpleNamespace(load=lambda: _settings(model="model/B")),
        _begin_analysis=lambda ctx, it: started.append(it),
    )
    item = SimpleNamespace(path=path, mtime_ns=42, analysis=None, analysis_status=None)
    owner.state.items.append(item)

    ai_analysis.analyze_item(owner, item)

    assert item.analysis is None
    assert len(started) == 1


def test_hydrate_miss_under_a_stale_profile_identity_does_not_poison_the_next_read(
    tmp_path, monkeypatch
) -> None:
    """A miss under one identity must not make a later read under another skip.

    The fixed bug (queue id ``task-ai-cache-identity-truth-2026-10-20``):
    ``hydrate_item`` marked the item checked BEFORE the disk read, so a miss
    under a stale identity (a domain/profile switch, a re-pointed backend) was
    permanent — when the entry was written under the CURRENT identity, every
    later overlay populate returned ``False`` without ever touching the disk.
    """
    _cache_dir(tmp_path, monkeypatch)
    path = Path("/gallery/frame.png")
    item = SimpleNamespace(path=path, mtime_ns=42, analysis=None)
    # A stale identity is a DIFFERENT BACKEND, not a different gallery mode
    # (the mode left the key on 2026-10-26).
    stale, fresh = _identity(_settings(model="model/B")), _identity()

    assert ai_cache.hydrate_item(item, stale) is False  # nothing cached yet
    expected = _result()
    ai_cache.save_analysis(path, 42, expected, fresh)

    assert ai_cache.hydrate_item(item, fresh) is True, "the identity switch was poisoned"
    assert item.analysis is not None
    assert item.analysis.description == expected.description


def test_hydrate_repeats_a_same_identity_miss_only_once(tmp_path, monkeypatch) -> None:
    """The "never re-read" optimisation survives for the identity that missed."""
    cache = _cache_dir(tmp_path, monkeypatch)
    path = Path("/gallery/frame.png")
    identity = _identity()
    item = SimpleNamespace(path=path, mtime_ns=42, analysis=None)

    assert ai_cache.hydrate_item(item, identity) is False

    reads: list = []
    real_load = ai_cache.load_cached_analysis

    def _counting_load(*args, **kwargs):
        reads.append(args)
        return real_load(*args, **kwargs)

    monkeypatch.setattr(ai_cache, "load_cached_analysis", _counting_load)
    assert ai_cache.hydrate_item(item, identity) is False
    assert reads == [], "a same-identity miss must not be re-read on every populate"
    assert cache.is_dir()


def test_analyze_item_hits_its_own_backend(tmp_path, monkeypatch) -> None:
    """The same identity still hits — the cache is not disabled wholesale."""
    from tabs.image_gallery.use_cases import ai_analysis

    _cache_dir(tmp_path, monkeypatch)
    path = Path("/gallery/frame.png")

    started: list = []
    owner = SimpleNamespace(
        state=SimpleNamespace(mode="camera", algorithms_profile=None, ai_profile=_AI_PROFILE, items=[]),
        widget=SimpleNamespace(refresh_card=lambda it: None),
        _judgment_domain="ai",
        _ai_settings_store=SimpleNamespace(load=lambda: _settings()),
        _begin_analysis=lambda ctx, it: started.append(it),
    )
    expected = _result()
    # Seed with the owner's OWN identity — the lookup the analyze path performs.
    ai_cache.save_analysis(path, 42, expected, ai_analysis.analysis_identity_for(owner))

    item = SimpleNamespace(path=path, mtime_ns=42, analysis=None)
    owner.state.items.append(item)

    ai_analysis.analyze_item(owner, item)

    assert item.analysis is not None
    assert item.analysis.description == expected.description
    assert item.analysis.sharpness == expected.sharpness
    assert started == []


# ---------------------------------------------------------------------------
# identity fields: every one of them rejects a cached result
# ---------------------------------------------------------------------------


def test_identity_rejects_a_different_model(tmp_path, monkeypatch) -> None:
    _cache_dir(tmp_path, monkeypatch)
    path, mtime = Path("/gallery/a.png"), 7
    ai_cache.save_analysis(path, mtime, _result(), _identity())

    assert ai_cache.load_cached_analysis(path, mtime, _identity()) is not None
    assert (
        ai_cache.load_cached_analysis(
            path, mtime, _identity(_settings(model="model/B"))
        )
        is None
    )


def test_identity_rejects_a_different_base_url(tmp_path, monkeypatch) -> None:
    _cache_dir(tmp_path, monkeypatch)
    path, mtime = Path("/gallery/a.png"), 7
    ai_cache.save_analysis(path, mtime, _result(), _identity())

    assert (
        ai_cache.load_cached_analysis(
            path, mtime, _identity(_settings(base_url="http://localhost:8080/v1"))
        )
        is None
    )


def test_the_gallery_mode_does_not_split_the_cache(tmp_path, monkeypatch) -> None:
    """The mode is not needed in VLM mode (owner decision 2026-10-26).

    The mode never reached the question (the axis set is the PROFILE's), yet it
    was the coarsest field in the KEY — and the analyse path filled it
    inconsistently (``''`` on one card, ``'camera'`` on the next, measured in ONE
    run), so one folder wrote two key sets and read neither back. Red-before: the
    same scorecard under ``mode='fidelity'`` was a MISS.
    """
    _cache_dir(tmp_path, monkeypatch)
    path, mtime = Path("/gallery/a.png"), 7
    ai_cache.save_analysis(path, mtime, _result(), _identity())

    hit = ai_cache.load_cached_analysis(path, mtime, _identity(mode="fidelity"))
    assert hit is not None, "the mode must not re-key an analysed card"

    empty = ai_cache.load_cached_analysis(path, mtime, _identity(mode=""))
    assert empty is not None, "an empty mode (the field the app actually sent) hits too"


def test_a_different_profile_is_not_a_miss_and_is_recorded(
    tmp_path, monkeypatch
) -> None:
    """The axis set is the ANSWER, not part of the question (2026-10-26).

    Inverted on purpose: the profile used to be in the identity, so a re-rolled
    heuristic offer re-keyed every card and a fully analyzed folder re-analyzed
    (measured 3 HIT / 7 MISS on 10 images with 10 entries on disk). The identity
    now names the backend/mode/sampling/prompt revision; the entry RECORDS which
    axes it answered (``"profile"``), so a reader still knows the axes.
    """
    cache = _cache_dir(tmp_path, monkeypatch)
    path, mtime = Path("/gallery/a.png"), 7
    ai_cache.save_analysis(path, mtime, _result(), _identity())

    other = _identity(profile=("sharpness", "noise"))
    hit = ai_cache.load_cached_analysis(path, mtime, other)
    assert hit is not None, (
        "a different axis set must not re-key the entry: the profile is recorded "
        "beside it, not hashed into the filename"
    )
    record = ai_cache.recorded_profile_for(path, mtime, other)
    assert record is not None and record["axes"] == list(PROFILE), (
        "the entry must say WHICH axes its numbers describe "
        f"(got {record!r})"
    )
    assert cache.is_dir()


def test_identity_rejects_a_different_reasoning_effort(tmp_path, monkeypatch) -> None:
    _cache_dir(tmp_path, monkeypatch)
    path, mtime = Path("/gallery/a.png"), 7
    ai_cache.save_analysis(path, mtime, _result(), _identity())

    assert (
        ai_cache.load_cached_analysis(
            path, mtime, _identity(reasoning_effort="high")
        )
        is None
    )


def test_identity_rejects_a_bumped_prompt_schema_version(tmp_path, monkeypatch) -> None:
    """Bumping ``PROMPT_SCHEMA_VERSION`` must invalidate every cached scorecard."""
    _cache_dir(tmp_path, monkeypatch)
    path, mtime = Path("/gallery/a.png"), 7
    ai_cache.save_analysis(path, mtime, _result(), _identity())

    bumped = _identity(schema_version=ai_cache.PROMPT_SCHEMA_VERSION + 1)
    assert ai_cache.load_cached_analysis(path, mtime, bumped) is None
    assert (
        ai_cache.load_cached_analysis(
            path, mtime, _identity(schema_version=ai_cache.PROMPT_SCHEMA_VERSION)
        )
        is not None
    )


# ---------------------------------------------------------------------------
# secrets never enter the key/payload; the payload identity is re-validated
# ---------------------------------------------------------------------------


def test_identity_ignores_the_api_key_and_has_no_secret() -> None:
    a = _identity(_settings(api_key="sk-first-value"))
    b = _identity(_settings(api_key="sk-other-value"))

    assert a == b, "rotating the API key must not invalidate the analysis cache"
    assert not any("secret" in str(v) for v in a.values())
    assert "api_key" not in a


def test_payload_stores_the_identity_but_never_the_api_key(tmp_path, monkeypatch) -> None:
    cache = _cache_dir(tmp_path, monkeypatch)
    path, mtime = Path("/gallery/a.png"), 7
    identity = _identity()
    ai_cache.save_analysis(path, mtime, _result(), identity)

    files = list(cache.glob("*.json"))
    assert len(files) == 1
    text = files[0].read_text(encoding="utf-8")
    data = json.loads(text)

    # The payload carries the KEY fields (the profile travels under "profile"
    # instead — it is recorded, not keyed; see the module docstring).
    assert data["identity"] == {
        field: identity[field] for field in ai_cache.IDENTITY_FIELDS
    }
    assert data["profile"]["axes"] == list(PROFILE)
    assert "sk-secret-value" not in text
    assert "api_key" not in data
    assert "api_key" not in data["identity"]
    assert files[0].name != f"{cache_key_for(path, mtime)}.json"  # identity in the key


def test_payload_identity_mismatch_is_a_miss_even_on_a_key_collision(
    tmp_path, monkeypatch
) -> None:
    """Defence in depth: the file key alone is not trusted."""
    cache = _cache_dir(tmp_path, monkeypatch)
    path, mtime = Path("/gallery/a.png"), 7
    identity = _identity()
    ai_cache.save_analysis(path, mtime, _result(), identity)

    cache_file = next(cache.glob("*.json"))
    data = json.loads(cache_file.read_text(encoding="utf-8"))
    data["identity"] = _identity(_settings(model="model/B"))  # simulate a collision
    cache_file.write_text(json.dumps(data), encoding="utf-8")

    assert ai_cache.load_cached_analysis(path, mtime, identity) is None


def test_legacy_pre_identity_entry_is_a_miss_not_a_migration(tmp_path, monkeypatch) -> None:
    """An old file (no identity, older version) is ignored — no crash, no upgrade."""
    cache = _cache_dir(tmp_path, monkeypatch)
    path, mtime = Path("/gallery/a.png"), 7
    ai_cache.save_analysis(path, mtime, _result(), _identity())

    saved = next(cache.glob("*.json"))
    data = json.loads(saved.read_text(encoding="utf-8"))
    data.pop("identity", None)
    data["version"] = 2  # pre-identity cache format
    legacy = cache / f"{cache_key_for(path, mtime)}.json"
    legacy.write_text(json.dumps(data), encoding="utf-8")
    saved.unlink()

    assert ai_cache.load_cached_analysis(path, mtime, _identity()) is None
    assert legacy.is_file(), "a legacy entry must not be migrated or swallowed"


def test_incomplete_identity_never_writes_an_unverifiable_entry(
    tmp_path, monkeypatch
) -> None:
    cache = _cache_dir(tmp_path, monkeypatch)
    ai_cache.save_analysis(Path("/gallery/a.png"), 7, _result(), {"model": "model/A"})
    assert list(cache.glob("*.json")) == []


def test_clear_removes_every_identity_for_the_image(tmp_path, monkeypatch) -> None:
    """A cache reset has no backend in hand: it must drop all variants."""
    _cache_dir(tmp_path, monkeypatch)
    path, mtime = Path("/gallery/a.png"), 7
    ai_cache.save_analysis(path, mtime, _result(), _identity())
    ai_cache.save_analysis(path, mtime, _result(), _identity(_settings(model="model/B")))

    assert ai_cache.clear_cached_analysis(path, mtime) is True
    assert ai_cache.load_cached_analysis(path, mtime, _identity()) is None
    assert (
        ai_cache.load_cached_analysis(path, mtime, _identity(_settings(model="model/B")))
        is None
    )


# ---------------------------------------------------------------------------
# content identity (owner, 2026-10-27 ``content-identity``)
# ---------------------------------------------------------------------------

#: The two writes below differ in ONE byte and have the same length, then get
#: the same ``mtime_ns`` restored — the archive-extraction / ``cp -p`` shape the
#: old ``path:mtime`` key could not tell apart.
_FRAME = b"frame-bytes-one"
_OTHER_FRAME = b"frame-bytes-two"
_MTIME_NS = 1_700_000_000_000_000_000


@pytest.fixture
def _content_index(tmp_path, monkeypatch):
    """Keep the digest index inside the test (never the owner's real cache)."""
    import services.io.project_package as project_package

    monkeypatch.setattr(
        project_package, "cache_kind_dir", lambda kind: tmp_path / "cache-root" / kind
    )
    content_digest._reset_state(drop_disk=True)
    yield content_digest
    content_digest._reset_state(drop_disk=True)


def _write_frame(path: Path, data: bytes = _FRAME) -> Path:
    path.write_bytes(data)
    os.utime(path, ns=(_MTIME_NS, _MTIME_NS))
    return path


def test_a_rewrite_that_restores_the_mtime_is_a_miss(
    tmp_path, monkeypatch, _content_index, requires_change_time
) -> None:
    """The owner's symptom: the old scorecard must not survive a content change."""
    _cache_dir(tmp_path, monkeypatch)
    path = _write_frame(tmp_path / "frame.png")
    ai_cache.save_analysis(path, _MTIME_NS, _result("from the FIRST bytes"), _identity())
    assert ai_cache.load_cached_analysis(path, _MTIME_NS, _identity()) is not None

    _write_frame(path, _OTHER_FRAME)  # same path, same mtime, other bytes

    assert ai_cache.load_cached_analysis(path, _MTIME_NS, _identity()) is None, (
        "a content change behind an unchanged (path, mtime) served the previous "
        "bytes' scorecard"
    )


def test_a_byte_identical_copy_under_another_name_is_a_hit(
    tmp_path, monkeypatch, _content_index
) -> None:
    """Same picture, new name -> one entry, so the analysis is never paid twice."""
    _cache_dir(tmp_path, monkeypatch)
    original = _write_frame(tmp_path / "a.png")
    ai_cache.save_analysis(original, _MTIME_NS, _result("paid once"), _identity())

    copy = tmp_path / "b.png"
    shutil.copy2(original, copy)  # keeps the mtime, new name
    assert copy.stat().st_mtime_ns == original.stat().st_mtime_ns

    hit = ai_cache.load_cached_analysis(copy, _MTIME_NS, _identity())

    assert hit is not None, "a byte-identical copy paid for the analysis again"
    assert hit.description == "paid once"
    # The folder gate agrees: both cards are already answered.
    probe = ai_cache.folder_cache_probe(
        [
            SimpleNamespace(path=original, mtime_ns=_MTIME_NS),
            SimpleNamespace(path=copy, mtime_ns=_MTIME_NS),
        ],
        _identity(),
    )
    assert probe["complete"] is True
    assert sorted(probe["results"]) == sorted([str(original), str(copy)])


def test_an_unreadable_file_keeps_the_path_keyed_form(tmp_path, monkeypatch, _content_index) -> None:
    """A failed digest must degrade to the old key, never to a shared entry."""
    _cache_dir(tmp_path, monkeypatch)
    path, mtime = Path("/gallery/missing.png"), 7
    assert content_digest.file_digest(path) == ""

    ai_cache.save_analysis(path, mtime, _result(), _identity())

    assert ai_cache.load_cached_analysis(path, mtime, _identity()) is not None
    # ...and the shared-entry half: a DIFFERENT unreadable path is not served it.
    assert ai_cache.load_cached_analysis(Path("/gallery/other.png"), mtime, _identity()) is None

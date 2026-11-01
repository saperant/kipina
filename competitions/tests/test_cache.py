import pytest

from competitions.cache import bump_data_version, cache_key, cached

pytestmark = pytest.mark.django_db


def test_cached_value_is_reused_until_data_changes(competition):
    calls = []

    def compute():
        calls.append(1)
        return len(calls)

    assert cached(competition, "results", 1, compute=compute) == 1
    assert cached(competition, "results", 1, compute=compute) == 1
    bump_data_version(competition)
    assert cached(competition, "results", 1, compute=compute) == 2
    assert len(calls) == 2


def test_keys_differ_per_competition_version_and_parts(competition):
    key = cache_key(competition, "results", 1)
    assert key != cache_key(competition, "results", 2)
    bump_data_version(competition)
    assert key != cache_key(competition, "results", 1)

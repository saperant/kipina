import pytest

from competitions.models import Competition, Membership, Role


@pytest.fixture
def make_user(django_user_model):
    def make(username="user", password="pw-For-tests-123", **kwargs):
        return django_user_model.objects.create_user(username=username, password=password, **kwargs)

    return make


@pytest.fixture
def user(make_user):
    return make_user("alice", email="alice@example.com")


@pytest.fixture
def competition(make_user):
    owner = make_user("owner")
    competition = Competition.objects.create(name="Kide 25", slug="kide25", created_by=owner)
    Membership.objects.create(competition=competition, user=owner, role=Role.OWNER)
    return competition


@pytest.fixture
def member(make_user, competition):
    """Create a user with the given role in ``competition``."""

    def make(role, username=None):
        user = make_user(username or f"{role}-user")
        Membership.objects.create(competition=competition, user=user, role=role)
        return user

    return make


@pytest.fixture(autouse=True)
def _clear_cache():
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()

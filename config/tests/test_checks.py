from config.checks import kipina_settings


def test_warns_about_empty_allowed_hosts(settings):
    settings.DEBUG = False
    settings.ALLOWED_HOSTS = []
    assert [w.id for w in kipina_settings(None)] == ["kipina.W001"]


def test_warns_about_open_signup_on_https(settings):
    settings.SIGNUP_MODE = "open"
    settings.SESSION_COOKIE_SECURE = True
    assert "kipina.W002" in [w.id for w in kipina_settings(None)]


def test_no_warnings_in_tests(settings):
    assert kipina_settings(None) == []

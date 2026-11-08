from collections.abc import Callable

import pytest

from opentrace_server.settings import Settings


@pytest.mark.parametrize(
    ("base_url", "explicit", "expected"),
    [
        ("https://opentrace.example.com", None, True),
        ("http://opentrace.example.com", None, True),  # plain HTTP off-host still gets Secure cookies
        ("http://192.168.1.20:8000", None, True),  # LAN access needs TLS or an explicit opt-out
        ("http://localhost:8000", None, False),
        ("http://127.0.0.1:8000", None, False),
        ("http://[::1]:8000", None, False),
        ("https://localhost:8443", None, True),
        ("http://localhost:8000", True, True),  # explicit setting wins over detection
        ("https://opentrace.example.com", False, False),
    ],
)
def test_secure_cookie_default_follows_the_base_url(
    make_settings: Callable[..., Settings], base_url: str, explicit: bool | None, expected: bool
) -> None:
    overrides: dict[str, object] = {"OPENTRACE_BASE_URL": base_url}
    if explicit is not None:
        overrides["OPENTRACE_COOKIE_SECURE"] = explicit
    assert make_settings(**overrides).secure_cookies is expected


def test_secrets_do_not_appear_in_settings_repr(make_settings: Callable[..., Settings]) -> None:
    settings = make_settings(OPENTRACE_SECRET_KEY="super-secret-key-value", OPENTRACE_BOOTSTRAP_TOKEN="boot-secret-1")
    shown = repr(settings)
    assert "super-secret-key-value" not in shown
    assert "boot-secret-1" not in shown

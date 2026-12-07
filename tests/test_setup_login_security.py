"""python -m pytest tests/test_setup_login_security.py"""

import base64
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import setup_login_security as setup  # noqa: E402

RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()
SITE_KEY = "6L" + "s" * 38
SECRET_KEY = "6L" + "k" * 38


@pytest.mark.parametrize(
    ("seconds", "code"),
    [(59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (2000000000, "279037")],
)
def test_codes_match_the_published_standard(seconds: int, code: str) -> None:
    assert setup.code_at(RFC_SECRET, seconds // 30) == code


def test_a_code_one_step_early_or_late_is_accepted_and_older_ones_are_not() -> None:
    now = 1234567890.0
    step = int(now // 30)
    for offset in (-1, 0, 1):
        assert setup.is_current_code(RFC_SECRET, setup.code_at(RFC_SECRET, step + offset), now)
    assert not setup.is_current_code(RFC_SECRET, setup.code_at(RFC_SECRET, step - 5), now)
    assert not setup.is_current_code(RFC_SECRET, "", now)


def test_a_new_secret_is_long_random_and_readable_by_apps() -> None:
    first, second = setup.new_secret(), setup.new_secret()
    assert first != second
    assert len(base64.b32decode(first)) == 20


@pytest.mark.parametrize(
    ("key", "looks_right"),
    [
        ("6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI", True),
        (SECRET_KEY, True),
        ("", False),
        ("6Lshort", False),
        ("my-password-pasted-by-mistake-0123456789", False),
        (SECRET_KEY + " extra", False),
    ],
)
def test_a_half_copied_or_wrong_paste_is_noticed(key: str, looks_right: bool) -> None:
    assert setup.looks_like_key(key) is looks_right


def run(
    answers: list[str], hidden: list[str], save: setup.Save | None = None, login_id: str = ""
) -> tuple[int, list[tuple[str, str, bool]], list[str]]:
    saved: list[tuple[str, str, bool]] = []
    said: list[str] = []
    visible, secret_input = iter([login_id, *answers]), iter(hidden)
    result = setup.run(
        ask=lambda _prompt: next(visible),
        ask_hidden=lambda _prompt: next(secret_input),
        say=said.append,
        show_qr=lambda _secret: (lambda: None),
        save=save or (lambda name, value, sensitive: saved.append((name, value, sensitive))),
        make_secret=lambda: RFC_SECRET,
        clock=lambda: 59.0,
    )
    return result, saved, said


def test_all_three_values_are_stored_once_the_phone_shows_the_right_code() -> None:
    result, saved, said = run(answers=[SITE_KEY, "000000", "287082"], hidden=["", SECRET_KEY])
    assert result == 0
    assert saved == [
        ("RECAPTCHA_SECRET_KEY", SECRET_KEY, True),
        ("RECAPTCHA_SITE_KEY", SITE_KEY, False),
        ("ADMIN_TOTP_SECRET", RFC_SECRET, True),
        ("ADMIN_USERNAME", setup.DEFAULT_LOGIN_ID, False),
    ]
    assert not any(SECRET_KEY in line or RFC_SECRET in line for line in said)


def test_nothing_is_stored_if_the_phone_never_shows_the_right_code() -> None:
    result, saved, _ = run(answers=[SITE_KEY] + ["000000"] * setup.CODE_TRIES, hidden=["", SECRET_KEY])
    assert result == 1
    assert saved == []


def test_the_login_id_and_a_new_password_are_stored_too() -> None:
    result, saved, said = run(
        answers=[SITE_KEY, "287082"], hidden=["a-new-long-password", "a-new-long-password", SECRET_KEY], login_id="Kervis.Admin"
    )
    assert result == 0
    assert ("ADMIN_USERNAME", "Kervis.Admin", False) in saved
    assert saved[-1] == ("ADMIN_PASSWORD", "a-new-long-password", True)
    assert not any("a-new-long-password" in line for line in said)


@pytest.mark.parametrize(
    ("login_id", "passwords"),
    [
        ("ab", [""]),
        ("has space", [""]),
        ("", ["short"]),
        ("", [" starts-with-a-space"]),
        ("", ["a-new-long-password", "typed-differently"]),
    ],
)
def test_nothing_is_stored_if_the_login_is_not_usable(login_id: str, passwords: list[str]) -> None:
    result, saved, _ = run(answers=[], hidden=passwords, login_id=login_id)
    assert result == 1
    assert saved == []


def test_a_failed_save_says_so_without_showing_any_secret() -> None:
    def refuse(_name: str, _value: str, _sensitive: bool) -> None:
        raise RuntimeError("not allowed")

    result, _, said = run(answers=[SITE_KEY, "287082"], hidden=["", SECRET_KEY], save=refuse)
    assert result == 1
    assert any("Could not save" in line for line in said)
    assert not any(SECRET_KEY in line or RFC_SECRET in line for line in said)


def test_the_qr_page_holds_a_picture_and_the_typed_key() -> None:
    pytest.importorskip("segno")
    page = setup.qr_page(RFC_SECRET).decode()
    assert "<svg" in page
    assert "GEZD GNBV" in page


@pytest.mark.parametrize(
    ("site_key", "secret_key"),
    [("", SECRET_KEY), (SITE_KEY, ""), (SITE_KEY, SITE_KEY), (SITE_KEY, "wrong"), ("wrong", SECRET_KEY)],
)
def test_nothing_is_stored_if_a_key_is_missing_or_badly_pasted(site_key: str, secret_key: str) -> None:
    result, saved, _ = run(answers=[site_key], hidden=["", secret_key])
    assert result == 1
    assert saved == []

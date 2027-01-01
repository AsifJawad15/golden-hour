"""The limits against password guessing, with a clock that the test moves by hand."""

from app.api.throttle import (
    MAX_KEYS,
    TRIES_PER_ADDRESS,
    TRIES_PER_EMAIL,
    WINDOW_SECONDS,
    LoginThrottle,
)


def test_one_address_can_not_try_many_emails() -> None:
    """The limit per email alone would allow one guess for every officer we have."""
    throttle = LoginThrottle(clock=lambda: 0.0)
    for number in range(TRIES_PER_ADDRESS):
        assert throttle.try_login(f"{number}@bcb.example", "10.0.0.1") == 0
    assert throttle.try_login("one.more@bcb.example", "10.0.0.1") > 0
    assert throttle.try_signup("10.0.0.1") > 0
    assert throttle.try_login("one.more@bcb.example", "10.0.0.2") == 0


def test_the_limit_ends_by_itself_and_a_right_password_resets_it() -> None:
    """An officer who mistyped must not stay locked out."""
    now = [0.0]
    throttle = LoginThrottle(clock=lambda: now[0])
    for _ in range(TRIES_PER_EMAIL):
        throttle.try_login("a@bcb.example", "10.0.0.1")
    assert throttle.try_login("a@bcb.example", "10.0.0.1") == WINDOW_SECONDS + 1
    now[0] = WINDOW_SECONDS + 1
    assert throttle.try_login("a@bcb.example", "10.0.0.1") == 0
    throttle.was_right("a@bcb.example", "10.0.0.1")
    for _ in range(TRIES_PER_EMAIL):
        assert throttle.try_login("a@bcb.example", "10.0.0.1") == 0


def test_made_up_emails_can_not_fill_the_memory() -> None:
    """The oldest entries are dropped once the list is full."""
    throttle = LoginThrottle(clock=lambda: 0.0)
    for number in range(MAX_KEYS + 50):
        throttle.try_login(f"{number}@x.example", f"address {number}")
    assert len(throttle._tries) == MAX_KEYS

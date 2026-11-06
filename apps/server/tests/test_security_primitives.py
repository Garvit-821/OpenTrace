from opentrace_server.security import passwords, tokens


def test_password_hash_roundtrip_and_rejection() -> None:
    stored = passwords.hash_password("correct horse battery staple")
    assert stored.startswith("$argon2id$")
    assert passwords.verify_password(stored, "correct horse battery staple")
    assert not passwords.verify_password(stored, "wrong password value")
    assert not passwords.verify_password("not-a-hash", "anything at all")
    assert not passwords.verify_password(stored, "x" * (passwords.MAX_LENGTH + 1))


def test_password_policy() -> None:
    assert passwords.validate_new_password("short") is not None
    assert passwords.validate_new_password("long enough password") is None
    assert passwords.validate_new_password("x" * (passwords.MAX_LENGTH + 1)) is not None


def test_tokens_are_random_and_hashed() -> None:
    a, b = tokens.new_token(), tokens.new_token()
    assert a != b
    assert len(a) >= 43
    assert tokens.token_hash(a) != a
    assert len(tokens.token_hash(a)) == 64
    assert tokens.same("abc", "abc")
    assert not tokens.same("abc", "abd")

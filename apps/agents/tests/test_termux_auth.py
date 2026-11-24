"""仿 JWT 签发/校验的离线测试：正常往返、过期、篡改、alg 降级、scope。"""

import base64
import json
import sys
from pathlib import Path

import pytest

# Termux 包不是 fridge_agents 的子包，按手机上真实用法从包目录导入。
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy" / "termux"))

from night_local import token_cli  # noqa: E402
from night_local.auth import (  # noqa: E402
    DEFAULT_DEV_SECRET,
    AuthError,
    mint,
    verify,
)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def test_mint_and_verify_roundtrip():
    token = mint({"sub": "phone-1", "scope": "night"}, DEFAULT_DEV_SECRET, ttl_seconds=60, now=1000)

    claims = verify(token, DEFAULT_DEV_SECRET, now=1000)

    assert claims["sub"] == "phone-1"
    assert claims["scope"] == "night"
    assert claims["exp"] == 1060


def test_token_segments_are_unpadded_base64url():
    token = mint({"sub": "phone-1"}, "s", now=1000)
    head, body, sig = token.split(".")

    assert "=" not in token
    assert json.loads(base64.urlsafe_b64decode(head + "=" * (-len(head) % 4)))["alg"] == "HS256"
    assert json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))["sub"] == "phone-1"


def test_expired_token_rejected():
    token = mint({"sub": "phone-1"}, "s", ttl_seconds=10, now=1000)

    with pytest.raises(AuthError) as excinfo:
        verify(token, "s", leeway=0, now=2000)

    assert excinfo.value.code == "TOKEN_EXPIRED"


def test_leeway_tolerates_small_skew():
    token = mint({"sub": "phone-1"}, "s", ttl_seconds=10, now=1000)

    assert verify(token, "s", leeway=30, now=1015)["sub"] == "phone-1"


def test_tampered_payload_rejected():
    head, _body, sig = mint({"sub": "phone-1"}, "s", now=1000).split(".")
    forged_body = _b64(json.dumps({"sub": "admin", "iat": 1000, "exp": 9999}).encode())

    with pytest.raises(AuthError) as excinfo:
        verify(f"{head}.{forged_body}.{sig}", "s", now=1000)

    assert excinfo.value.code == "TOKEN_SIGNATURE_INVALID"


def test_alg_none_is_rejected():
    head = _b64(json.dumps({"alg": "none", "typ": "JWT"}).encode())
    body = _b64(json.dumps({"sub": "phone-1", "exp": 9999}).encode())

    with pytest.raises(AuthError) as excinfo:
        verify(f"{head}.{body}.", "s", now=1000)

    assert excinfo.value.code == "TOKEN_ALG_REJECTED"


def test_wrong_secret_rejected():
    token = mint({"sub": "phone-1"}, "secret-a", now=1000)

    with pytest.raises(AuthError) as excinfo:
        verify(token, "secret-b", now=1000)

    assert excinfo.value.code == "TOKEN_SIGNATURE_INVALID"


def test_scope_mismatch_rejected():
    token = mint({"sub": "phone-1", "scope": "night"}, "s", now=1000)

    with pytest.raises(AuthError) as excinfo:
        verify(token, "s", required_scope="admin", now=1000)

    assert excinfo.value.code == "TOKEN_SCOPE_DENIED"


def test_missing_sub_rejected():
    with pytest.raises(AuthError) as excinfo:
        mint({"scope": "night"}, "s", now=1000)

    assert excinfo.value.code == "TOKEN_CLAIMS_INVALID"


def test_malformed_tokens_rejected():
    for bad in ("", "a.b", "a.b.c.d"):
        with pytest.raises(AuthError) as excinfo:
            verify(bad, "s", now=1000)
        assert excinfo.value.code == "TOKEN_MALFORMED"


def test_cli_mints_and_verifies(capsys, monkeypatch):
    monkeypatch.setenv("AF_MEMORY_SECRET", "unit-test-only-" + "x" * 32)
    assert token_cli.main(["new", "--sub", "phone-9", "--scope", "night"]) == 0
    token = capsys.readouterr().out.strip()

    assert token_cli.main(["verify", token, "--required-scope", "night"]) == 0
    assert "phone-9" in capsys.readouterr().out


@pytest.mark.parametrize("secret", ["", "short", DEFAULT_DEV_SECRET])
def test_cli_rejects_missing_or_public_default_secret(capsys, monkeypatch, secret):
    monkeypatch.setenv("AF_MEMORY_SECRET", secret)
    assert token_cli.main(["new", "--sub", "phone-9"]) == 2
    assert "SECRET_INVALID" in capsys.readouterr().out

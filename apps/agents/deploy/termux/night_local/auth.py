"""实验性 HS256 token 工具；客户端持有签名密钥时不能证明独立设备身份。"""

import base64
import hashlib
import hmac
import json
import time

DEFAULT_DEV_SECRET = "agentfridge-termux-mvp-shared-secret-2026"
ALG = "HS256"
ALLOWED_ALGS = frozenset({ALG})
MAX_TOKEN_BYTES = 8192


class AuthError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code
        self.message = message or code


def require_secret(value: str | None) -> str:
    """Fail closed for missing, short, or publicly distributed development keys."""
    secret = (value or "").strip()
    if len(secret.encode("utf-8")) < 32 or secret == DEFAULT_DEV_SECRET:
        raise AuthError("SECRET_INVALID", "必须配置至少 32 字节的独立密钥")
    return secret


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    try:
        return base64.urlsafe_b64decode(text + padding)
    except (ValueError, TypeError) as exc:
        raise AuthError("TOKEN_MALFORMED", "段不是合法 base64url") from exc


def _sign(signing_input: bytes, secret: str) -> bytes:
    return hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()


def mint(
    claims: dict,
    secret: str,
    *,
    ttl_seconds: int = 86400,
    now: int | None = None,
) -> str:
    """签发 token；claims 必须含 sub，其余字段原样保留。"""
    if not isinstance(claims, dict) or not claims.get("sub"):
        raise AuthError("TOKEN_CLAIMS_INVALID", "claims 必须包含 sub")
    issued = int(now if now is not None else time.time())
    payload = {**claims, "iat": issued, "exp": issued + int(ttl_seconds)}
    header = {"alg": ALG, "typ": "JWT"}
    head = _b64encode(json.dumps(header, separators=(",", ":"), sort_keys=True).encode())
    body = _b64encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    signing_input = f"{head}.{body}".encode("ascii")
    return f"{head}.{body}.{_b64encode(_sign(signing_input, secret))}"


def verify(
    token: str,
    secret: str,
    *,
    leeway: int = 60,
    required_scope: str | None = None,
    now: int | None = None,
) -> dict:
    """校验 token 并返回 claims；任何不符都抛 AuthError。"""
    if not isinstance(token, str) or not token.strip():
        raise AuthError("TOKEN_MALFORMED", "token 为空")
    if len(token.encode("utf-8")) > MAX_TOKEN_BYTES:
        raise AuthError("TOKEN_MALFORMED", "token 过长")
    parts = token.strip().split(".")
    if len(parts) != 3:
        raise AuthError("TOKEN_MALFORMED", "token 段数不为 3")
    head_text, body_text, sig_text = parts

    try:
        header = json.loads(_b64decode(head_text).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AuthError("TOKEN_MALFORMED", "头部不是合法 JSON") from exc
    if not isinstance(header, dict) or header.get("alg") not in ALLOWED_ALGS:
        # 明确拒绝 alg=none 等降级攻击
        raise AuthError("TOKEN_ALG_REJECTED", "不接受的签名算法")

    expected = _sign(f"{head_text}.{body_text}".encode("ascii"), secret)
    if not hmac.compare_digest(_b64decode(sig_text), expected):
        raise AuthError("TOKEN_SIGNATURE_INVALID", "签名不匹配")

    try:
        claims = json.loads(_b64decode(body_text).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AuthError("TOKEN_MALFORMED", "载荷不是合法 JSON") from exc
    if not isinstance(claims, dict):
        raise AuthError("TOKEN_CLAIMS_INVALID", "载荷不是对象")

    current = int(now if now is not None else time.time())
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject.strip():
        raise AuthError("TOKEN_CLAIMS_INVALID", "缺少 sub")
    expires_at = claims.get("exp")
    if not isinstance(expires_at, int):
        raise AuthError("TOKEN_CLAIMS_INVALID", "缺少 exp")
    if current > expires_at + int(leeway):
        raise AuthError("TOKEN_EXPIRED", "token 已过期")
    if required_scope is not None and claims.get("scope") != required_scope:
        raise AuthError("TOKEN_SCOPE_DENIED", "scope 不匹配")
    return claims

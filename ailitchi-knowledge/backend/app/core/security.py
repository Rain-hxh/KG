"""
模块名称：核心安全工具模块

职责：提供密码哈希校验和本项目内部 JWT access token 编解码能力。

主要能力：
- 使用 PBKDF2 生成和校验密码哈希。
- 使用 HS256 生成包含 user_id 与 tenant_id 的 access token。
- 解码并校验 access token 的签名、类型和过期时间。

依赖：标准库 hashlib、hmac、base64、json，以及核心配置 settings。

不负责内容：
- 不负责用户登录 API。
- 不负责 RBAC 权限判断。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.config import settings


@dataclass(frozen=True)
class TokenPayload:
    """JWT 解码后的访问令牌载荷。

    输入来自解码后的 token；输出给 API 依赖层用于识别当前用户与租户。
    不包含权限列表，权限仍由 RBAC 模块实时判断。
    """

    subject: str
    tenant_id: str
    token_type: str
    expires_at: datetime


class InvalidTokenError(ValueError):
    """Raised when a JWT cannot be decoded or validated."""


def hash_password(password: str) -> str:
    """生成密码哈希。

    password 是用户提交的明文密码；返回值是带算法、迭代次数、salt 和 digest 的字符串。
    本函数不保存用户，也不负责密码复杂度策略。
    """

    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 390000)
    return "pbkdf2_sha256$390000$%s$%s" % (
        base64.urlsafe_b64encode(salt).decode("ascii"),
        base64.urlsafe_b64encode(digest).decode("ascii"),
    )


def verify_password(password: str, password_hash: str) -> bool:
    """校验明文密码是否匹配既有哈希。

    password 是待验证明文；password_hash 是数据库保存的哈希字符串。
    返回 True 表示匹配，格式错误或算法不支持时返回 False。
    """

    try:
        algorithm, iterations_text, salt_text, digest_text = password_hash.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        iterations = int(iterations_text)
        salt = base64.urlsafe_b64decode(salt_text.encode("ascii"))
        expected_digest = base64.urlsafe_b64decode(digest_text.encode("ascii"))
    except (ValueError, TypeError):
        return False

    actual_digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual_digest, expected_digest)


def create_access_token(
    subject: object,
    tenant_id: object,
    expires_delta: timedelta | None = None,
) -> str:
    """创建访问令牌。

    subject 表示用户 ID，tenant_id 表示用户所属租户，expires_delta 可覆盖默认过期时间。
    返回 HS256 JWT 字符串；不写入数据库，也不分配权限。
    """

    expires_at = datetime.now(UTC) + (
        expires_delta or timedelta(minutes=settings.access_token_expire_minutes)
    )
    payload = {
        "sub": str(subject),
        "tenant_id": str(tenant_id),
        "type": "access",
        "exp": int(expires_at.timestamp()),
    }
    return _encode_jwt(payload)


def decode_access_token(token: str) -> TokenPayload:
    """解码并校验访问令牌。

    token 是 Bearer token 内容；返回 TokenPayload。
    签名错误、类型错误、缺少 subject/tenant_id 或过期时抛出 InvalidTokenError。
    """

    payload = _decode_jwt(token)
    token_type = str(payload.get("type", ""))
    subject = str(payload.get("sub", ""))
    tenant_id = str(payload.get("tenant_id", ""))
    expires_at = datetime.fromtimestamp(int(payload.get("exp", 0)), UTC)

    if token_type != "access" or not subject or not tenant_id:
        raise InvalidTokenError("Invalid access token payload")
    if expires_at <= datetime.now(UTC):
        raise InvalidTokenError("Access token expired")

    return TokenPayload(
        subject=subject,
        tenant_id=tenant_id,
        token_type=token_type,
        expires_at=expires_at,
    )


def _encode_jwt(payload: dict[str, Any]) -> str:
    """将载荷编码为 HS256 JWT 字符串。"""

    header = {"alg": settings.jwt_algorithm, "typ": "JWT"}
    if header["alg"] != "HS256":
        raise ValueError("Only HS256 tokens are supported")

    header_segment = _base64url_json(header)
    payload_segment = _base64url_json(payload)
    signing_input = f"{header_segment}.{payload_segment}".encode("ascii")
    signature = hmac.new(
        settings.jwt_secret_key.encode("utf-8"),
        signing_input,
        hashlib.sha256,
    ).digest()
    signature_segment = _base64url_encode(signature)
    return f"{header_segment}.{payload_segment}.{signature_segment}"


def _decode_jwt(token: str) -> dict[str, Any]:
    """校验 JWT 签名并返回原始载荷字典。"""

    try:
        header_segment, payload_segment, signature_segment = token.split(".", 2)
    except ValueError as exc:
        raise InvalidTokenError("Invalid token format") from exc

    signing_input = f"{header_segment}.{payload_segment}".encode("ascii")
    expected_signature = hmac.new(
        settings.jwt_secret_key.encode("utf-8"),
        signing_input,
        hashlib.sha256,
    ).digest()
    actual_signature = _base64url_decode(signature_segment)
    if not hmac.compare_digest(actual_signature, expected_signature):
        raise InvalidTokenError("Invalid token signature")

    header = json.loads(_base64url_decode(header_segment))
    if header.get("alg") != "HS256" or header.get("typ") != "JWT":
        raise InvalidTokenError("Invalid token header")

    return json.loads(_base64url_decode(payload_segment))


def _base64url_json(data: dict[str, Any]) -> str:
    """将 JSON 对象转换为 JWT 使用的 base64url 片段。"""

    return _base64url_encode(json.dumps(data, separators=(",", ":")).encode("utf-8"))


def _base64url_encode(data: bytes) -> str:
    """编码为无 padding 的 base64url 字符串。"""

    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _base64url_decode(data: str) -> bytes:
    """解码无 padding 的 base64url 字符串。"""

    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + padding).encode("ascii"))

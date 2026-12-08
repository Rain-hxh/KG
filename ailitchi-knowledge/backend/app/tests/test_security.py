import uuid

from app.core.security import create_access_token, decode_access_token, hash_password, verify_password


def test_password_hash_verification_accepts_only_original_password() -> None:
    password_hash = hash_password("Admin@123456")

    assert password_hash != "Admin@123456"
    assert verify_password("Admin@123456", password_hash) is True
    assert verify_password("wrong-password", password_hash) is False


def test_jwt_token_round_trip_preserves_user_and_tenant() -> None:
    user_id = uuid.uuid4()
    tenant_id = uuid.uuid4()

    token = create_access_token(subject=user_id, tenant_id=tenant_id)
    payload = decode_access_token(token)

    assert payload.subject == str(user_id)
    assert payload.tenant_id == str(tenant_id)
    assert payload.token_type == "access"

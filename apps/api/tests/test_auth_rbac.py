import pytest


@pytest.mark.asyncio
async def test_auth_bootstrap_login_rbac_and_session_revocation(client):
    # First bootstrap succeeds and returns an admin bearer token
    boot = await client.post(
        "/api/v1/auth/bootstrap",
        json={"username": "root", "password": "strong-password-1", "display_name": "Root Admin"},
    )
    assert boot.status_code == 201
    admin_token = boot.json()["access_token"]
    admin_headers = {"Authorization": f"Bearer {admin_token}"}

    # Second bootstrap must be rejected with 409
    boot2 = await client.post(
        "/api/v1/auth/bootstrap",
        json={"username": "other", "password": "strong-password-2"},
    )
    assert boot2.status_code == 409

    # Wrong password returns 401
    bad_login = await client.post(
        "/api/v1/auth/login",
        json={"username": "root", "password": "wrong-password"},
    )
    assert bad_login.status_code == 401

    # Valid admin token works for /auth/me
    me = await client.get("/api/v1/auth/me", headers=admin_headers)
    assert me.status_code == 200
    assert me.json()["role"] == "admin"
    assert me.json()["authenticated"] is True

    # Invalid bearer token returns 401
    bad_me = await client.get("/api/v1/auth/me", headers={"Authorization": "Bearer invalid-token"})
    assert bad_me.status_code == 401

    # Admin creates a viewer user
    viewer_res = await client.post(
        "/api/v1/users",
        headers=admin_headers,
        json={"username": "alice", "password": "viewer-password-1", "role": "viewer"},
    )
    assert viewer_res.status_code == 201
    viewer_id = viewer_res.json()["id"]

    viewer_login = await client.post(
        "/api/v1/auth/login",
        json={"username": "alice", "password": "viewer-password-1"},
    )
    assert viewer_login.status_code == 200
    viewer_headers = {"Authorization": f"Bearer {viewer_login.json()['access_token']}"}

    # Viewer cannot list or create users (403)
    assert (await client.get("/api/v1/users", headers=viewer_headers)).status_code == 403
    assert (
        await client.post(
            "/api/v1/users",
            headers=viewer_headers,
            json={"username": "bob", "password": "bob-password-1", "role": "operator"},
        )
    ).status_code == 403

    # Deactivating viewer revokes their active session immediately
    patch_res = await client.patch(
        f"/api/v1/users/{viewer_id}",
        headers=admin_headers,
        json={"is_active": False},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["is_active"] is False

    revoked_me = await client.get("/api/v1/auth/me", headers=viewer_headers)
    assert revoked_me.status_code == 401

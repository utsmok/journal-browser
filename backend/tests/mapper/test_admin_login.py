"""The mapper API is closed without the admin login, whatever the route."""

from conftest import requires_db

PASSWORD = "mapper-test-password"


@requires_db
async def test_every_route_but_status_needs_the_admin_token(mapper_client, monkeypatch):
    # Here, as in conftest: other tests reload the app's modules.
    from journal_browser.config import reset_settings_cache
    from journal_browser.main import app
    from journal_browser.routers.admin.auth import require_admin

    app.dependency_overrides.pop(require_admin)
    monkeypatch.setenv("JB_ADMIN_PASSWORD", PASSWORD)
    reset_settings_cache()

    paths = {
        (path.replace("{", "").replace("}", ""), method.upper())
        for path, operations in app.openapi()["paths"].items()
        if path.startswith("/api/v1/mapper/")
        for method in operations
    }
    assert len(paths) > 20
    for path, method in sorted(paths):
        status = (await mapper_client.request(method, path)).status_code
        assert status == (200 if path.endswith("/mapper/status") else 401), (method, path)

    token = (await mapper_client.post("/api/v1/admin/login", json={"password": PASSWORD})).json()
    created = await mapper_client.post(
        "/api/v1/mapper/projects",
        json={"name": "n", "brief": "b"},
        headers={"Authorization": f"Bearer {token['token']}"},
    )
    assert created.status_code == 200, created.text

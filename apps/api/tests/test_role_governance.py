from app.harness.role_schema import RolePackageManifest, enforce_least_privilege


def test_dynamic_role_gets_dyn_prefix():
    manifest = RolePackageManifest(
        id="ui_designer",
        name="UI 设计师",
        is_dynamic=True,
        capabilities=["ui", "design"],
        allowed_tools=["workspace_files"],
    )
    assert manifest.id == "dyn_ui_designer"


def test_enforce_least_privilege_intersects_tools():
    allowed, rejected = enforce_least_privilege(
        requested_tools=["workspace_files", "sandbox_shell", "http_allowlist"],
        authorized_tools=["workspace_files", "search_skill"],
    )
    assert allowed == ["workspace_files"]
    assert rejected == ["sandbox_shell", "http_allowlist"]

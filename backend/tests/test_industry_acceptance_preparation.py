from scripts.industry_runtime_inventory import sanitized_container
import pytest


def test_inventory_does_not_export_environment_commands_or_connection_secrets():
    key = b"one-private-snapshot-key-00000000"
    secret = "never-export-credential"
    obj = {
        "Id": "a" * 64,
        "Name": "/backend",
        "Image": "sha256:" + "b" * 64,
        "State": {"Running": True, "Status": "running"},
        "Path": "python",
        "Args": ["--secret", secret],
        "Config": {
            "Env": [
                "TUSHARE_TOKEN=" + secret,
                "DATABASE_URL=postgresql://user:" + secret + "@db/postgres",
                "OTHER_SECRET=" + secret,
            ],
            "Labels": {"com.docker.compose.service": "backend"},
        },
    }
    result = sanitized_container(obj, key)
    assert secret not in str(result) and "postgresql://" not in str(result)
    assert "OTHER_SECRET" not in str(result)
    assert (
        result["credential_present_in_env"]
        and not result["account_scope_present_in_env"]
    )
    assert not set(result) & {"Env", "Args", "Config", "Path"}


def test_inventory_tags_compare_only_inside_the_same_snapshot():
    obj = {"Id": "a" * 64, "Config": {"Env": ["TUSHARE_TOKEN=same-key"]}}
    one = sanitized_container(obj, b"a" * 32)
    two = sanitized_container(obj, b"a" * 32)
    other = sanitized_container(obj, b"b" * 32)
    assert one["credential_env_tag"] == two["credential_env_tag"]
    assert one["credential_env_tag"] != other["credential_env_tag"]


def test_preflight_missing_materials_never_approves_collection_or_release():
    from app.services.industry_acceptance_preflight import preflight

    report = preflight()
    assert report["status"] == "blocked"
    assert report["provider_calls"] == report["model_calls"] == 0
    assert (
        report["collection_approved"] is report["production_release_approved"] is False
    )
    assert {c["check"] for c in report["checks"] if c["status"] == "blocked"} >= {
        "manifest",
        "source_materials",
        "runtime_inventory",
    }


def test_inventory_private_output_never_overwrites_or_accepts_public_directory(
    tmp_path,
):
    from scripts.industry_runtime_inventory import save_private
    import pytest

    target = tmp_path / "private" / "snapshot.json"
    save_private(target, {"credential_tag": "fixture-only"})
    assert target.stat().st_mode & 0o077 == 0
    with pytest.raises(FileExistsError):
        save_private(target, {"replacement": True})
    public = tmp_path / "public"
    public.mkdir()
    public.chmod(0o755)
    with pytest.raises(ValueError):
        save_private(public / "out.json", {})


def test_compat_mode_refuses_open_v2_or_model_credentials(monkeypatch):
    import pytest
    from app.core.config import settings
    from scripts.launch_industry_compat import validate_closed_mode

    monkeypatch.setattr(settings, "industry_collection_v2_enabled", True)
    with pytest.raises(ValueError, match="CLOSED_FEATURES"):
        validate_closed_mode()
    monkeypatch.setattr(settings, "industry_collection_v2_enabled", False)
    monkeypatch.setattr(settings, "gemini_api_key", "synthetic-only")
    with pytest.raises(ValueError, match="EMPTY_MODEL_KEYS"):
        validate_closed_mode()


@pytest.mark.parametrize(
    "flag",
    [
        "full_analysis_beta_enabled",
        "full_analysis_user_enabled",
        "full_analysis_user_open_enrollment",
        "full_analysis_paid_execution_enabled",
    ],
)
def test_compat_mode_refuses_full_report_openings(monkeypatch, flag):
    from app.core.config import settings
    from scripts.launch_industry_compat import validate_closed_mode

    monkeypatch.setattr(settings, flag, True)
    with pytest.raises(ValueError, match="CLOSED_FEATURES"):
        validate_closed_mode()

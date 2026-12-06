"""G3 structural preflight never self-certifies production usability."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from scripts.chat_candidate_acceptance import Candidate, EXPECTED_CHECKS, append_observation, assess, digest


def candidate(**values):
    return Candidate(release_id="candidate-abc123", commit="a" * 40, backend_image="sha256:" + "b" * 64,
                     frontend_image="sha256:" + "c" * 64, schema_version="h2c3d4e5f6g7",
                     origin="https://candidate.example.test", index_sha256="d" * 64,
                     environment="private_candidate", **values)


def observation(pin, **values):
    return {"kind": "http_preflight", "candidate_sha256": digest(pin.model_dump()),
            "observed_at": datetime.now(timezone.utc).isoformat(), "environment": pin.environment,
            "checks": {key: True for key in EXPECTED_CHECKS}, "passed": True,
            "model_calls": 0, "valid_chat_requests_sent": 0, "authenticated_conversation_accepted": False, **values}


def test_two_dates_of_healthy_http_are_not_two_accepted_trading_days(tmp_path):
    pin = candidate(); path = tmp_path / "observations.jsonl"
    for days in (1, 0):
        append_observation(path, digest(pin.model_dump()), observation(pin, observed_at=(datetime.now(timezone.utc) - timedelta(days=days)).isoformat()))
    result = assess(pin, path)
    assert result["http_preflight_passed"] is True
    assert result["g3_release_accepted"] is False
    assert "TWO_VERIFIED_TRADING_DAYS" in result["pending"]
    assert "GOOGLE_LOGIN_AND_NEW_CONVERSATION" in result["pending"]


def test_releases_cannot_be_mixed_and_tamper_is_not_silently_reset(tmp_path):
    pin = candidate(); path = tmp_path / "observations.jsonl"
    append_observation(path, digest(pin.model_dump()), observation(pin))
    before = path.read_bytes()
    changed = pin.model_copy(update={"commit": "e" * 40})
    with pytest.raises(ValueError): append_observation(path, digest(changed.model_dump()), observation(changed))
    assert path.read_bytes() == before
    row = json.loads(before)
    row["model_calls"] = 1
    path.write_text(json.dumps(row) + "\n")
    with pytest.raises(ValueError): assess(pin, path)


@pytest.mark.parametrize("values", [
    {"passed": True, "checks": {key: False for key in EXPECTED_CHECKS}},
    {"observed_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()},
    {"authenticated_conversation_accepted": True}, {"model_calls": 1},
])
def test_declared_success_without_valid_measurement_is_rejected_before_append(tmp_path, values):
    pin = candidate(); path = tmp_path / "observations.jsonl"
    with pytest.raises(ValueError): append_observation(path, digest(pin.model_dump()), observation(pin, **values))
    assert not path.read_bytes()


def test_symlink_ledger_and_credential_bearing_origin_are_rejected(tmp_path):
    path = tmp_path / "real"; path.write_text("safe")
    link = tmp_path / "link"; link.symlink_to(path)
    pin = candidate()
    with pytest.raises(OSError): append_observation(link, digest(pin.model_dump()), observation(pin))
    with pytest.raises(ValueError): pin.model_copy().model_validate({**pin.model_dump(), "origin": "https://user:secret@example.test"})


def test_incomplete_assessment_is_not_exit_zero(tmp_path, monkeypatch):
    from scripts.chat_candidate_acceptance import main
    pin = candidate(); path = tmp_path / 'ledger.jsonl'
    manifest = tmp_path / 'candidate.json'; manifest.write_text(pin.model_dump_json())
    append_observation(path, digest(pin.model_dump()), observation(pin))
    monkeypatch.setattr('sys.argv', ['check', 'assess', '--candidate', str(manifest), '--ledger', str(path), '--output', str(tmp_path/'result.json')])
    assert main() == 2


def test_output_cannot_replace_append_only_ledger(tmp_path, monkeypatch):
    from scripts.chat_candidate_acceptance import main
    pin = candidate(); path = tmp_path / 'ledger.jsonl'
    manifest = tmp_path / 'candidate.json'; manifest.write_text(pin.model_dump_json())
    append_observation(path, digest(pin.model_dump()), observation(pin))
    original = path.read_bytes()
    monkeypatch.setattr('sys.argv', ['check', 'assess', '--candidate', str(manifest), '--ledger', str(path), '--output', str(path)])
    with pytest.raises(ValueError): main()
    assert path.read_bytes() == original

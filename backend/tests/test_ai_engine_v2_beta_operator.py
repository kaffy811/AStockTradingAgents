"""The operator boundary rejects non-private or changed executable material."""
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace
import pytest
from app.ai_engine_v2.beta_scope import fingerprint

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('beta_r2_operator',ROOT/'scripts/run_ai_beta_source.py')
operator=importlib.util.module_from_spec(spec);spec.loader.exec_module(operator)


def test_private_config_rejects_public_permissions_symlink_and_oversize(tmp_path):
    p=tmp_path/'private';p.write_bytes(b'abc');p.chmod(0o600)
    assert operator.private_read(p)==b'abc'
    with pytest.raises(ValueError):operator.private_read(p,2)
    p.chmod(0o644)
    with pytest.raises(ValueError):operator.private_read(p)
    link=tmp_path/'symlink';link.symlink_to(p)
    with pytest.raises(ValueError):operator.private_read(link)


def test_empty_or_partial_executor_list_is_not_a_fixed_candidate(tmp_path):
    p=tmp_path/'executor.json';p.write_text(json.dumps({'files':{}}));p.chmod(0o600)
    with pytest.raises(ValueError):operator.verify_executor({'executor_manifest':str(p),'executor_sha256':fingerprint({})})
    files={'scripts/run_ai_beta_source.py':__import__('hashlib').sha256((ROOT/'scripts/run_ai_beta_source.py').read_bytes()).hexdigest()}
    p.write_text(json.dumps({'files':files}))
    with pytest.raises(ValueError,match='CLOSURE_INCOMPLETE'):
        operator.verify_executor({'executor_manifest':str(p),'executor_sha256':fingerprint(files)})


@pytest.mark.parametrize('files',[{'../secret.py':'0'*64},{'/tmp/file.py':'0'*64},{'scripts/run_ai_beta_source.py':'0'*64}])
def test_executor_path_or_changed_content_is_rejected(tmp_path,files):
    p=tmp_path/'executor.json';p.write_text(json.dumps({'files':files}));p.chmod(0o600)
    with pytest.raises(ValueError):operator.verify_executor({'executor_manifest':str(p),'executor_sha256':fingerprint(files)})

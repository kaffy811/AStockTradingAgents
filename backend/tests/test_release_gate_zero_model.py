"""Offline HTTP/Compose fault injection: deployment cannot dispatch generation."""
from dataclasses import asdict, replace
from email.message import Message
from hashlib import sha256
from io import BytesIO
import json
from unittest.mock import Mock
from uuid import uuid4

import pytest

from tests.test_release_gate import gate, candidate, panxiao_fixture  # noqa: F401


@pytest.fixture
def replay_fixture():
    return {'session_id':str(uuid4()), 'client_turn_id':str(uuid4()), 'assistant_id':str(uuid4()),
            'answer_sha256':'a'*64, 'payload_sha256':'b'*64}


@pytest.fixture
def zero_release(candidate,replay_fixture):
    m=replace(candidate.m,replay_fixture=replay_fixture)
    result=gate.Release(m,candidate.manifest_path,state_dir=candidate.journal.directory)
    result.service_hashes=candidate.service_hashes
    result.runtime_environment=candidate.runtime_environment
    return result


@pytest.mark.parametrize('path,body', [
    ('/stock/000333.SZ/report-chat',{'force_refresh':True}),
    ('/chat/sessions',{'title':'smoke'}),
    ('/chat/sessions/'+str(uuid4())+'/messages',{'content':'600519行情'}),
    ('/localization/english',{'texts':['profit']}),
    ('/llm/test',{'message':'authorization test'}),
    ('/llm/test-pro',{'message':'authorization test'}),
    ('/internal/full-analyses',{'build_id':'c'*64}),
    ('/auth/google?next=/llm/test',{'credential':'synthetic'}),
    ('/stock/000333.SZ/report-chat',None),
    ('/llm/test',None),
    ('/internal/full-analyses/unknown/retry',None),
    ('/stocks/market-snapshot?force_refresh=true',None),
])
def test_deploy_transport_blocks_generation_before_http(path,body):
    p=gate.Probe();p.client=Mock()
    with pytest.raises(gate.GateError,match='GENERATION_REQUEST_FORBIDDEN_IN_DEPLOY_MODE'):
        p.request('https://candidate.example.test',path,body=body,expected_status=403)
    p.client.open.assert_not_called()


def test_full_smoke_refuses_default_probe_before_login_or_model(monkeypatch,candidate):
    p=gate.Probe();p.client=Mock();hook=Mock();monkeypatch.setattr(gate,'run',hook)
    with pytest.raises(gate.GateError,match='MODEL_ACCEPTANCE_EXPLICIT_OPT_IN_REQUIRED'):
        gate.auth_smoke(p,candidate.m)
    p.client.open.assert_not_called();hook.assert_not_called()


@pytest.mark.parametrize('mode,allowed', [('model-acceptance',False),('deploy',True),('unexpected',False)])
def test_mode_cannot_be_upgraded_implicitly(candidate,mode,allowed):
    with pytest.raises(gate.GateError):
        gate.Release(candidate.m,candidate.manifest_path,mode=mode,allow_model_calls=allowed)


def test_no_fixture_stops_before_hooks_and_migrations(candidate,monkeypatch):
    r=gate.Release(candidate.m,candidate.manifest_path);command=Mock();monkeypatch.setattr(gate,'run',command)
    with pytest.raises(gate.GateError,match='DEPLOY_REPLAY_FIXTURE_REQUIRED'):r.deploy()
    command.assert_not_called()


def test_report_original_required_before_deployment(zero_release,monkeypatch):
    zero_release.m=replace(zero_release.m,report_fixture={'symbol':'000333.SZ','report_id':22842,'question':'EPS'})
    command=Mock();monkeypatch.setattr(gate,'run',command)
    with pytest.raises(gate.GateError,match='DEPLOY_REPORT_ARCHIVE_REQUIRED'):zero_release.deploy()
    command.assert_not_called()


@pytest.mark.parametrize('fault', [None,'account','turn','evidence'])
def test_auth_and_evidence_readback_use_real_probe_guard(monkeypatch,zero_release,fault):
    requests=[];f=zero_release.m.replay_fixture
    def open_request(req,timeout):
        requests.append((req.get_method(),req.full_url))
        path=req.full_url.split('/api/v1',1)[1]
        responses={
            '/auth/google/config':{'enabled':True,'nonce':'offline-test-nonce','client_id':'offline-client'},
            '/auth/google':{'access_token':'synthetic-offline-token'},
            '/auth/me':{'id':zero_release.m.smoke_user_id,'is_active':True,'is_admin':False},
            f"/chat/sessions/{f['session_id']}/turns/{f['client_turn_id']}":{'status':'completed','result':{'assistant_message_id':f['assistant_id']}},
            f"/chat/sessions/{f['session_id']}/messages/{f['assistant_id']}/evidence":{'answer_sha256':f['answer_sha256'],'payload_sha256':f['payload_sha256']},
        }
        if fault=='account':responses['/auth/me']['id']=str(uuid4())
        if fault=='turn':responses[f"/chat/sessions/{f['session_id']}/turns/{f['client_turn_id']}"]['status']='failed'
        if fault=='evidence':responses[f"/chat/sessions/{f['session_id']}/messages/{f['assistant_id']}/evidence"]['answer_sha256']='c'*64
        response=BytesIO(json.dumps(responses[path]).encode());response.status=200
        response.headers=Message();response.headers['Content-Type']='application/json';return response
    zero_release.probe.client=Mock();zero_release.probe.client.open.side_effect=open_request
    monkeypatch.setattr(gate,'run',Mock(return_value='synthetic.google.token'))
    if fault:
        with pytest.raises(gate.GateError):gate.deployment_smoke(zero_release.probe,zero_release.m)
    else:
        result=gate.deployment_smoke(zero_release.probe,zero_release.m)
        assert result.session_id==f['session_id'] and result.assistant_id==f['assistant_id']
        assert result.report_request_id is None and result.report_nonce is None
    assert [url for method,url in requests if method=='POST']==[zero_release.m.candidate_url+'/api/v1/auth/google']


@pytest.mark.parametrize('bad', ['hash','html','truncated'])
def test_archive_failure_cannot_pass_or_fallback_to_download(zero_release,bad):
    content=b'%PDF-1.7\noriginal';digest=sha256(content).hexdigest()
    body=BytesIO(b'changed' if bad=='hash' else content);body.status=200;body.headers=Message()
    body.headers['Content-Type']='text/html' if bad=='html' else 'application/pdf'
    if bad=='truncated':body=BytesIO(content[:5]);body.status=200;body.headers=Message();body.headers['Content-Type']='application/pdf'
    zero_release.probe.client=Mock();zero_release.probe.client.open.return_value=body
    with pytest.raises(gate.GateError,match='REPORT_ARCHIVE_SMOKE_FAILED'):
        zero_release.probe.report_archive(zero_release.m.candidate_url,{'symbol':'000333.SZ','report_id':22842},digest,token='synthetic')
    assert zero_release.probe.client.open.call_count==1
    req=zero_release.probe.client.open.call_args.args[0]
    assert req.get_method()=='GET' and f'/pdf/{digest}.pdf' in req.full_url


def test_archive_reads_exact_hash_addressed_original(zero_release):
    content=b'%PDF-1.7\noriginal';digest=sha256(content).hexdigest();response=BytesIO(content);response.status=200
    response.headers=Message();response.headers['Content-Type']='application/pdf'
    zero_release.probe.client=Mock();zero_release.probe.client.open.return_value=response
    zero_release.probe.report_archive(zero_release.m.candidate_url,{'symbol':'000333.SZ','report_id':22842},digest,token='synthetic')


def test_panxiao_read_checks_keep_data_checks_without_questions(panxiao_fixture):
    now,index,quote=panxiao_fixture;p=Mock();p.request.side_effect=[index,{'items':[quote]}]
    gate.panxiao_read_smoke(p,'https://candidate.example.test','synthetic',watchlist_symbol='000001',now=now)
    assert p.request.call_count==2
    assert all('body' not in c.kwargs for c in p.request.call_args_list)


@pytest.mark.parametrize('fail', [None,'public_read'])
def test_deploy_mode_switch_and_rollback_preserve_read_only_scope(monkeypatch,zero_release,fail):
    r=zero_release;m=r.m;codes=[];active=m.previous_id
    def run(args,*,code,**kwargs):
        nonlocal active
        codes.append(code)
        if code=='IMAGE_IDENTITY_UNAVAILABLE':return m.commit
        if code=='CANDIDATE_HEAD_UNAVAILABLE':return m.expected_head
        if code=='PROXY_SWITCH_FAILED':active=m.release_id
        if code=='PROXY_ROLLBACK_FAILED':active=m.previous_id
        return ''
    monkeypatch.setattr(gate,'run',run);r.check_candidate_project=Mock();r.verify_images=Mock()
    def identity(origin,release_id,**kwargs):
        if origin==m.public_url and fail and release_id==m.release_id:raise gate.GateError('READ_ONLY_FAILURE')
    r.probe.identity=Mock(side_effect=identity)
    r.probe.request=Mock(side_effect=lambda *a,**k:{'release_id':active})
    smoke=gate.SmokeResult('synthetic',**m.replay_fixture)
    deploy=Mock(return_value=smoke);model=Mock(side_effect=AssertionError('MODEL_SMOKE_MUST_NOT_RUN'))
    translate=Mock(side_effect=AssertionError('TRANSLATION_MUST_NOT_RUN'));receipt=Mock(side_effect=AssertionError('MODEL_RECEIPT_MUST_NOT_RUN'))
    monkeypatch.setattr(gate,'deployment_smoke',deploy);monkeypatch.setattr(gate,'auth_smoke',model)
    monkeypatch.setattr(gate,'translation_smoke',translate);monkeypatch.setattr(gate,'replay_smoke',Mock())
    r.verify_model_receipt=receipt;monkeypatch.setattr(gate.time,'monotonic',Mock(side_effect=[0,m.observe_seconds]))
    if fail:
        with pytest.raises(gate.GateError,match='CANDIDATE_ROLLED_BACK'):r.deploy()
        assert r.journal.read().phase=='schema_verified'
    else:
        r.deploy();assert r.journal.read().phase=='released'
    assert r.journal.read().validation_mode=='deploy'
    assert deploy.call_count==1
    model.assert_not_called();translate.assert_not_called();receipt.assert_not_called()


def test_equal_schema_does_not_start_a_migration(monkeypatch,zero_release):
    r=zero_release;r.m=replace(r.m,previous_head=r.m.expected_head)
    def run(args,*,code,**kwargs):
        if code=='IMAGE_IDENTITY_UNAVAILABLE':return r.m.commit
        if code=='CANDIDATE_HEAD_UNAVAILABLE':return r.m.expected_head
        if code=='PRIVATE_CANDIDATE_START_FAILED':raise gate.GateError('STOP_BEFORE_START')
        assert code!='MIGRATION_FAILED'
        return ''
    monkeypatch.setattr(gate,'run',run);r.check_candidate_project=Mock();r.verify_images=Mock();r.probe.identity=Mock()
    with pytest.raises(gate.GateError,match='STOP_BEFORE_START'):r.deploy()
    assert r.journal.read().phase=='schema_verified'


def test_mode_fingerprint_and_resume_cannot_share_acceptance(monkeypatch,zero_release):
    r=zero_release;paid=gate.Release(r.m,r.manifest_path,mode='model-acceptance',allow_model_calls=True)
    hashes=r.service_hashes();env=r.runtime_environment()
    assert r.fingerprint(hashes,env)!=paid.fingerprint(hashes,env)
    r.journal.read();r.journal.write(gate.ReleaseState(r.fingerprint(hashes,env),r.m.release_id,'ta-migration-'+'a'*32))
    command=Mock();monkeypatch.setattr(gate,'run',command)
    with pytest.raises(gate.GateError,match='RELEASE_RESUME_VALIDATION_MODE_MISMATCH'):r.deploy(resume=True)
    command.assert_not_called()


@pytest.mark.parametrize('mode,flag', [('model-acceptance',False),('deploy',True)])
def test_cli_refuses_inconsistent_modes_before_reading_manifest(monkeypatch,mode,flag):
    args=['release_gate.py','--mode',mode]+(['--allow-model-calls'] if flag else [])+['/missing.json']
    monkeypatch.setattr(gate.sys,'argv',args)
    controller=Mock();monkeypatch.setattr(gate,'Release',controller)
    assert gate.main()==1;controller.assert_not_called()


@pytest.mark.parametrize('field,value', [
    ('session_id','../../messages'),('assistant_id',str(uuid4()).upper()),
    ('answer_sha256','not-a-hash'),('payload_sha256',None),('extra','unrecognized'),
])
def test_invalid_manifest_replay_cannot_be_used(zero_release,tmp_path,field,value):
    config=tmp_path/'runtime';config.write_text('SYNTHETIC=1\n')
    hook=tmp_path/'hook';hook.write_text('#!/bin/sh\nexit 0\n');hook.chmod(0o700)
    fixture={**zero_release.m.replay_fixture,field:value}
    m=replace(zero_release.m,config_file=str(config),preflight_hook=str(hook),
              credential_hook=str(hook),proxy_hook=str(hook),replay_fixture=fixture)
    with pytest.raises(gate.GateError,match='INVALID_REPLAY_SMOKE_FIXTURE'):m.validate()


def test_explicit_model_mode_preserves_legacy_journal_fingerprint(candidate):
    m=asdict(candidate.m);m.pop('replay_fixture');m.pop('report_archive_sha256')
    hashes=candidate.service_hashes();env=candidate.runtime_environment()
    legacy=sha256(json.dumps([m,hashes,env],sort_keys=True).encode()).hexdigest()
    assert candidate.fingerprint(hashes,env)==legacy


def test_string_false_cannot_enable_probe_generation():
    with pytest.raises(gate.GateError,match='INVALID_MODEL_CALL_OPT_IN'):gate.Probe(allow_model_calls='false')


def test_standalone_model_acceptance_never_deploys_or_changes_journal(monkeypatch,candidate):
    r=candidate;r.m=replace(r.m,gemini_model='gemini-3.8-flash',report_fixture={'report_id':42})
    r.check_model_configuration=Mock();r.verify_images=Mock();r.probe.identity=Mock();r.check_assets=Mock()
    smoke=gate.SmokeResult('private','session','turn','assistant','a','b',report_request_id='c'*32,report_nonce='d'*32)
    generate=Mock(return_value=smoke);verify=Mock();replay=Mock()
    monkeypatch.setattr(gate,'auth_smoke',generate);r.verify_model_receipt=verify
    monkeypatch.setattr(gate,'replay_smoke',replay)
    r.deploy=Mock(side_effect=AssertionError('NO_DEPLOYMENT'));r.switch=Mock(side_effect=AssertionError('NO_CUTOVER'))
    r.migrate=Mock(side_effect=AssertionError('NO_MIGRATION'));r.journal.write=Mock(side_effect=AssertionError('NO_DEPLOYMENT_JOURNAL'))
    result=r.accept_model()
    assert result['scope']=='model_smoke_only_not_full_report_publication'
    assert 'private' not in json.dumps(result)
    generate.assert_called_once();verify.assert_called_once_with(smoke)
    replay.assert_called_once_with(r.probe,r.m.public_url,smoke)
    r.deploy.assert_not_called();r.switch.assert_not_called();r.migrate.assert_not_called();r.journal.write.assert_not_called()


def test_model_acceptance_requires_candidate_ready_before_any_generation(monkeypatch,candidate):
    r=candidate;r.m=replace(r.m,gemini_model='gemini-3.8-flash',report_fixture={'report_id':42})
    r.check_model_configuration=Mock();r.verify_images=Mock();r.probe.identity=Mock(side_effect=gate.GateError('WRONG_DEPLOYED_VERSION'))
    model=Mock();monkeypatch.setattr(gate,'auth_smoke',model)
    with pytest.raises(gate.GateError,match='WRONG_DEPLOYED_VERSION'):r.accept_model()
    model.assert_not_called()


def test_model_acceptance_rejects_resume_before_reading_manifest(monkeypatch):
    monkeypatch.setattr(gate.sys,'argv',['release_gate.py','--mode','model-acceptance','--allow-model-calls','--resume','/missing.json'])
    controller=Mock();monkeypatch.setattr(gate,'Release',controller)
    assert gate.main()==1;controller.assert_not_called()


def test_newer_schema_cannot_skip_explicit_market_read_probes(monkeypatch,zero_release):
    r=zero_release;r.m=replace(r.m,expected_head='g1b2c3d4e5f6',smoke_watchlist_symbol='000001')
    assert r.m.market_probes_required
    monkeypatch.setattr(gate,'authenticate',Mock(return_value='synthetic'))
    monkeypatch.setattr(gate,'replay_smoke',Mock());reads=Mock();monkeypatch.setattr(gate,'panxiao_read_smoke',reads)
    gate.deployment_smoke(r.probe,r.m)
    reads.assert_called_once_with(r.probe,r.m.candidate_url,'synthetic',watchlist_symbol='000001')
    assert replace(r.m,app_env='production',smoke_watchlist_symbol=None).market_probes_required

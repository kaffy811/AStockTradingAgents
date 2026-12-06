"""R41-01: signed malformed originals must produce bounded domain rejection."""
import json
import pytest
from app.ai_engine_v2.beta_equity_source import FIELDS, parse_original, BetaSourceRejected
from tests.test_ai_engine_v2_beta_equity_source import source, gate


BAD = [[], None, 'text', 123, {'code': True}, {'code': 0, 'data': []},
       {'code': 0, 'data': None}, {'code': 0, 'data': {'fields': [[1]], 'items': []}},
       {'code': 0, 'data': {'fields': [None], 'items': []}},
       {'code': 0, 'data': {'fields': list(FIELDS['daily']), 'items': {}}},
       {'code': 0, 'data': {'fields': list(FIELDS['daily']), 'items': [None]}},
       {'code': 0, 'data': {'fields': list(FIELDS['daily']), 'items': [[1]]}},
       {'code': 0, 'data': {'fields': list(FIELDS['daily']), 'items': [], 'has_more': True}}]


@pytest.mark.parametrize('payload', BAD)
def test_signed_wrong_json_shapes_are_stable_domain_refusals(source, payload):
    archive = source['archive']; kw = source['kwargs']
    old = archive.read_signed('receipt', kw['daily_receipt_ref'])
    old['payload_sha256'] = archive.write_raw(json.dumps(payload).encode())
    ref = archive.write_signed('receipt', old)
    with pytest.raises(BetaSourceRejected, match='^BETA_SOURCE_NOT_ADMITTED$') as error:
        gate(source).admit(**{**kw, 'daily_receipt_ref': ref})
    assert error.value.reason_code.startswith('BETA_')


@pytest.mark.parametrize('raw', [b'{', b'\xff', b'{"code":0,"code":0}', b'NaN'])
def test_invalid_json_decoder_is_bounded(source, raw):
    archive=source['archive']; kw=source['kwargs']
    receipt=archive.read_signed('receipt',kw['daily_receipt_ref'])
    receipt['payload_sha256']=archive.write_raw(raw)
    ref=archive.write_signed('receipt',receipt)
    with pytest.raises(BetaSourceRejected):gate(source).admit(**{**kw,'daily_receipt_ref':ref})


def test_normal_original_remains_admitted(source):
    assert str(gate(source).admit(**source['kwargs']).close) == '21'

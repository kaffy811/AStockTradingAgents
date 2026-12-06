"""Entirely synthetic provider responses, signed by an isolated test archive."""
from copy import deepcopy
from datetime import datetime, timedelta
from uuid import uuid4

import httpx

from app.datasource.industry_source_client import ArchivedTushareClient, FIELDS
from app.services.chat_industry_ranking import MARKET_ZONE
from app.services.industry_publication_quality import L1, digest
from app.services.industry_source_admission import ArchivedInputAdmission, SourceProfile
from tests.industry_v2_fixtures import inputs_for

IDENTITY = {'release_id': 'fixture-candidate', 'image_sha256': '1' * 64, 'manifest_sha256': '2' * 64, 'account_ref': '3' * 64}
KEY = b'isolated-source-archive-key-000001'


class FixturePermit:
    account_ref = IDENTITY['account_ref']
    """Not an account-wide ledger; only for fake HTTP transport tests."""
    def __init__(self):
        self.keys = set()

    async def outcome(self, *args):
        pass

    async def reserve(self, key, endpoint, params_hash):
        if key in self.keys:
            return False
        self.keys.add(key)
        return True


async def archived_bundle(archive, mutate=None, *, day=None, sectors=None):
    data = inputs_for(day=day,sectors=sectors)
    day = data.trade_date
    timestamp = datetime.combine(day, datetime.min.time(), MARKET_ZONE).replace(hour=16, minute=5)
    catalogue1 = [{'index_code': code + '.SI', 'industry_name': name, 'parent_code': '0', 'level': 'L1'}
                  for code, name in L1.items()]
    catalogue2 = [{'index_code': str(int(code) + 1) + '.SI', 'industry_name': name + '合成子类',
                   'parent_code': code, 'level': 'L2'} for code, name in L1.items()]
    profile = SourceProfile(catalogue_l1=catalogue1, catalogue_l2=catalogue2,
                            minimum_listed_per_exchange={'SSE': 1, 'SZSE': 1, 'BSE': 1})
    payloads = {}

    def put(api, params, rows):
        payloads[(api, tuple(sorted(params.items())))] = rows

    date_string = day.strftime('%Y%m%d')
    put('trade_cal', {'exchange': 'SSE', 'start_date': date_string, 'end_date': date_string},
        [{'exchange': 'SSE', 'cal_date': date_string, 'is_open': 1,
          'pretrade_date': (day - timedelta(days=1)).strftime('%Y%m%d')}])
    put('index_classify', {'level': 'L1', 'src': 'SW2021'}, deepcopy(catalogue1))
    put('index_classify', {'level': 'L2', 'src': 'SW2021'}, deepcopy(catalogue2))
    master = []
    for symbol in [*data.security_master_codes, '000001.SZ', '920001.BJ']:
        exchange = {'SH': 'SSE', 'SZ': 'SZSE', 'BJ': 'BSE'}[symbol[-2:]]
        master.append({'ts_code': symbol, 'symbol': symbol[:6], 'name': '合成证券',
            'exchange': exchange, 'list_status': 'L', 'list_date': '20200101', 'delist_date': None})
    for status in ('L', 'P'):
        for exchange in ('all', 'SSE', 'SZSE', 'BSE'):
            params = {'list_status': status}
            if exchange != 'all': params['exchange'] = exchange
            put('stock_basic', params, [deepcopy(row) for row in master
                                       if row['list_status'] == status and (exchange == 'all' or row['exchange'] == exchange)])
    daily = deepcopy(data.quote_rows)
    daily.extend({**daily[0], 'ts_code': symbol} for symbol in ('000001.SZ', '920001.BJ'))
    put('daily', {'trade_date': date_string}, daily)
    put('suspend_d', {'trade_date': date_string, 'suspend_type': 'S'}, [])
    member_plans = {}
    for code, entry in data.membership.items():
        child = str(int(code) + 1) + '.SI'
        rows = [{**row, 'l2_code': child, 'l2_name': L1[code] + '合成子类',
                 'l3_code': child, 'l3_name': '合成三级'} for row in entry.rows]
        put('index_member_all', {'l1_code': code + '.SI', 'is_new': 'Y'}, deepcopy(rows))
        put('index_member_all', {'l2_code': child, 'is_new': 'Y'}, deepcopy(rows))
        member_plans[code] = child
    if mutate:
        mutate(payloads)

    async def handle(request):
        import json
        body = json.loads(request.content)
        rows = payloads[(body['api_name'], tuple(sorted(body['params'].items())))]
        fields = list(FIELDS[body['api_name']])
        return httpx.Response(200, json={'code': 0, 'msg': None,
            'data': {'fields': fields, 'items': [[row[field] for field in fields] for row in rows]}})

    client = ArchivedTushareClient('fixture-only-token', archive, FixturePermit(), **IDENTITY,
                                  transport=httpx.MockTransport(handle), _clock=lambda: timestamp)
    references = {}
    for api, params_tuple in payloads:
        references[(api, params_tuple)] = await client.fetch(uuid4(), api, dict(params_tuple))

    def ref(api, **params):
        return references[(api, tuple(sorted(params.items())))]

    bundle = {'version': 1, 'trade_date': date_string, 'profile_ref': digest(profile.model_dump(mode='json')),
        'calendar': ref('trade_cal', exchange='SSE', start_date=date_string, end_date=date_string),
        'classification_l1': ref('index_classify', level='L1', src='SW2021'),
        'classification_l2': ref('index_classify', level='L2', src='SW2021'),
        'master': {f'{exchange}:{status}': ref('stock_basic', **({'list_status': status} if exchange == 'all'
                                    else {'list_status': status, 'exchange': exchange}))
                   for status in ('L', 'P') for exchange in ('all', 'SSE', 'SZSE', 'BSE')},
        'memberships': {code: {'parent': ref('index_member_all', l1_code=code+'.SI', is_new='Y'),
            'children': {child: ref('index_member_all', l2_code=child, is_new='Y')}}
            for code, child in member_plans.items()},
        'daily': ref('daily', trade_date=date_string),
        'suspensions': ref('suspend_d', trade_date=date_string, suspend_type='S')}
    bundle_ref = archive.write_signed('bundle', bundle)
    admission = ArchivedInputAdmission(archive, profile, **IDENTITY)
    return admission, bundle_ref, bundle, payloads

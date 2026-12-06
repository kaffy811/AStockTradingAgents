"""Synthetic recordings only; neither today's prices nor source completeness proof."""
from datetime import datetime, timedelta

from app.services.chat_industry_ranking import MARKET_ZONE
from app.services.industry_publication_quality import RecordedInputs, digest


def inputs_for(*, sectors=None, missing=0, day=None, prefix='样本') -> RecordedInputs:
    day = day or datetime.now(MARKET_ZONE).date() - timedelta(days=1)
    sectors = sectors or {'801780': ('银行', 2), '801120': ('食品饮料', 2)}

    def source(kind, minute):
        return {'observed_at': datetime.combine(day, datetime.min.time(), MARKET_ZONE).replace(hour=16, minute=minute),
            'payload_sha256': digest({'fixture': kind}), 'completeness': 'verified',
            'verification_ref': digest({'operator_verified_fixture': kind}), 'raw_ref': 'private-fixture:' + kind}

    memberships, rows, master = {}, [], []
    sequence = 0
    for code, (name, count) in sectors.items():
        members = []
        for index in range(count):
            sequence += 1
            symbol = f'{600000+sequence:06d}.SH'
            master.append(symbol)
            members.append({'ts_code': symbol, 'l1_code': code + '.SI', 'l1_name': name,
                'name': f'{prefix}{index}', 'in_date': '20200101', 'out_date': None, 'is_new': 'Y'})
            if index < count - missing:
                rows.append({'ts_code': symbol, 'trade_date': day.strftime('%Y%m%d'),
                    'open': 10, 'high': 12, 'low': 9, 'close': 11, 'pre_close': 10,
                    'change': 1, 'pct_chg': 10, 'vol': 100, 'amount': 1000})
        memberships[code] = {'source': source(code, 1), 'period_basis': 'target_day_recording', 'rows': members}
    return RecordedInputs(dataset_key='sw2021_l1_pilot_eod_v2', trade_date=day,
        classification_ref=digest('fixture-sw2021'), calendar_source=source('calendar', 0),
        calendar_row={'exchange': 'SSE', 'cal_date': day.strftime('%Y%m%d'), 'is_open': 1},
        membership=memberships, quote_source=source('daily', 2), quote_rows=rows,
        security_master_codes=master, security_master_ref=digest(master))


class SyntheticRecordingAdmission:
    """Repository state tests only. NOT real source-admission acceptance.

    The separate archive tests use actual authenticated files and reconciliation.
    """
    async def verify_inputs(self, inputs, cutoff):
        assert inputs.quote_source.raw_ref.startswith('private-fixture:')

    async def verify_publication(self, publication, cutoff):
        assert publication.dataset_key == 'sw2021_l1_pilot_eod_v2'

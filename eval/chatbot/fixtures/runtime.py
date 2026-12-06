"""Synthetic I/O fixtures. This module cannot inspect gold expectations."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace

NOW = datetime(2026,12,4,8,10,tzinfo=timezone.utc)
MASTER = json.loads(Path(__file__).with_name('master.json').read_text())

class Clock(datetime):
    ticks=0
    @classmethod
    def now(cls,tz=None):
        cls.ticks+=1
        value=NOW+timedelta(microseconds=cls.ticks*100)
        return value.astimezone(tz) if tz else value.replace(tzinfo=None)

class FrameSource:
    def __init__(self, profile, calls):
        self.profile,self.calls=profile,calls
    def note(self, operation, **kw):
        self.calls.append({'operation':operation,'arguments':kw})
    def price(self, code):
        index=next((i for i,r in enumerate(MASTER) if r['symbol']==code[:6]),0)
        return Decimal('12.30')+Decimal(index)
    def quote(self,market,symbol,**kw):
        self.note('quote',market=market,symbol=symbol,**kw)
        if self.profile in {'all_missing','source_failure'}:return None
        return {'market':'CN','symbol':symbol,'ts_code':symbol+('.SH' if symbol.startswith('6') else '.SZ'),
            'price':str(self.price(symbol)),'change_pct':'+1.00%','currency':'CNY','provider':'audit_fixture',
            'as_of':'2026-12-03T07:00:00+00:00' if self.profile=='stale_quote' else '2026-12-04T07:00:00+00:00',
            'stale':self.profile=='stale_quote','session_state':'suspended' if self.profile=='suspended' else 'closed','quote_type':'close','fixture_only':True}
    def bars(self,market,symbol,limit=20,**kw):
        self.note('daily',market=market,symbol=symbol,limit=limit,**kw)
        if self.profile in {'all_missing','source_failure','suspended'}:return []
        dates=[];d=NOW.date()
        while len(dates)<50:
            if d.weekday()<5:dates.append(d)
            d-=timedelta(days=1)
        rows=[]
        for i,d in enumerate(reversed(dates)):
            close=self.price(symbol)-Decimal(49-i)*Decimal('0.05')
            rows.append({'market':market,'symbol':symbol,'ts_code':symbol+('.SH' if symbol.startswith('6') else '.SZ'),
                'provider':'audit_fixture','currency':'CNY','as_of':d.isoformat()+'T07:00:00+00:00',
                'close':str(close),'open':str(close),'high':str(close+1),'low':str(close-1),
                'volume':'1000','adjustment_requested':'none','fixture_only':True})
        return rows[-limit:]
    async def vendor(self, endpoint, ts_code='', **kw):
        import pandas as pd
        self.note('vendor.'+endpoint,ts_code=ts_code,**kw)
        if self.profile in {'all_missing','source_failure'}:raise TimeoutError('synthetic source failure')
        row=next((r for r in MASTER if r['symbol']==ts_code[:6]),MASTER[0])
        price=self.price(ts_code)
        # Baseline vendor fixture is a fully available previous close. The
        # quote fixture separately tests today's close vs realtime labelling.
        common={'ts_code':ts_code,'trade_date':'20261203'}
        if endpoint=='stock_basic':
            return pd.DataFrame([{**common,'name':row['short_name'],'fullname':row['short_name'],'industry':row['industry'],
                'exchange':row['exchange'],'list_date':'20000101','list_status':'L'}])
        if endpoint=='daily':
            return pd.DataFrame([{**common,'close':float(price),'change':0.1,'pct_chg':1.0,'vol':1000,'amount':12300}])
        if endpoint=='daily_basic':
            pb=None if self.profile in {'vendor_missing','negative_equity'} else 2 if self.profile=='pb_discrepancy' else float(price/10)
            return pd.DataFrame([{**common,'close':float(price),'pe':10,'pe_ttm':None if self.profile=='loss_pe' else 10,
                'pb':pb,'ps_ttm':2,'dv_ttm':4.0,'dv_ratio':4.0,'turnover_rate':0.5,'total_mv':float(price*10000),'circ_mv':100000}])
        if endpoint=='fina_indicator':
            return pd.DataFrame([{'ts_code':ts_code,'ann_date':'20261030','available_at':'2026-10-30T10:00:00Z',
                'end_date':'20260930','eps':1.23,'bps':-10 if self.profile=='negative_equity' else 10,
                'roe':12.3,'roe_waa':12.3,'roa':1.2,'grossprofit_margin':30,'netprofit_margin':15,
                'debt_to_assets':50,'netprofit_yoy':5}])
        return pd.DataFrame([])
    def media(self, market,symbol,hours_back=72,limit=20):
        self.note('news',market=market,symbol=symbol,hours_back=hours_back,limit=limit)
        name=next((r['short_name'] for r in MASTER if r['symbol']==symbol),symbol)
        items=[{'title':'行业资金流入榜：部分公司居前','summary':name+' '+symbol+'在行业榜单中被提及。',
            'url':'https://finance.eastmoney.com/a/synthetic-rank.html','publish_time':'2026-12-04 15:30:00'}]
        if self.profile!='noise_news':
            items.append({'title':name+'发布公司事项公告','summary':'合成公司事件，不是实际新闻。',
                'url':'https://finance.eastmoney.com/a/synthetic-direct.html',
                'publish_time':'2026-11-15 10:00:00' if self.profile=='news_30_days' else '2026-12-03 10:00:00'})
        if self.profile in {'all_missing','source_failure'}:items=[]
        return {'market':market,'symbol':symbol,'items':items,'data_quality':{'status':'limited'},'fixture_only':True}

class Result:
    rowcount=1
    def __init__(self,items=()):self.items=list(items)
    def scalars(self):return self
    def mappings(self):return self
    def all(self):return self.items
    def first(self):return self.items[0] if self.items else None
    def scalar_one_or_none(self):return self.first()
    def scalar(self):return self.first()

class MemoryDB:
    """SQL storage boundary only. Actual coreference, deltas and memory updates run."""
    def __init__(self,session):self.session=session;self.messages=[];self.info={}
    async def execute(self,statement,*args,**kw):
        sql=str(statement).lower()
        if sql.startswith('update chat_sessions'):
            params=statement.compile().params
            self.session.session_metadata=params['session_metadata']
            return Result()
        if 'from chat_messages' in sql:return Result(list(reversed(self.messages))[:8])
        if 'from chat_sessions' in sql:return Result([self.session])
        return Result()
    async def rollback(self):pass
    async def flush(self):pass
    async def commit(self):pass
    def add(self,obj):pass

class LocalSessionFactory:
    def __init__(self, db):self.db=db
    def __call__(self):return self
    async def __aenter__(self):return self.db
    async def __aexit__(self,*args):return False

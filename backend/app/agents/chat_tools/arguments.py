"""Tool input schemas are enforced again by the server, independently of LLM JSON."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class QuoteArguments(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    market: Literal['CN'] = 'CN'
    symbol: str = Field(pattern=r'^\d{6}$')
    ts_code: str | None = Field(default=None, pattern=r'^\d{6}\.(SH|SZ|BJ)$')
    name: str = Field(default='', max_length=100)

    @model_validator(mode='after')
    def same_security(self):
        if self.ts_code and self.ts_code.partition('.')[0] != self.symbol:
            raise ValueError('SECURITY_MISMATCH')
        return self


class IndustryMarketArguments(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    market: Literal['CN'] = 'CN'

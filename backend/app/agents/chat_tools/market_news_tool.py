"""Server-owned market news capability; fixed source, no arbitrary URL."""
from pydantic import BaseModel, ConfigDict, Field
from app.agents.chat_tools.base import BaseTool
from app.agents.chat_tools.tool_result import ToolResult


class MarketNewsArguments(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    question: str = Field(max_length=10000)
    topic: str = Field(default='', max_length=40, pattern=r'^[\w\u4e00-\u9fff·-]*$')


class GetMarketNewsTool(BaseTool):
    arguments_model = MarketNewsArguments
    timeout_seconds = 10

    @property
    def name(self):
        return 'get_market_news_tool'

    async def run(self, db, **kwargs):
        from app.services.chat_market_news import market_news_digest
        result = await market_news_digest(kwargs['question'], topic=kwargs.get('topic', ''))
        return ToolResult(ok=bool(result['metadata'].get('market_news_publication')), tool_name=self.name,
                          summary='按明确时间范围检索A股市场媒体消息', data=result, source='market_keyword_news')

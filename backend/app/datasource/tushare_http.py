"""Bounded, HTTPS-only calls to the Tushare Pro JSON endpoint."""
import httpx

from app.core.config import settings


def fetch_tushare_rows(api: str, params: dict, fields: str, *, timeout: float = 10) -> list[dict]:
    if not settings.tushare_token:
        raise RuntimeError("Tushare 未配置")
    with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
        response = client.post("https://api.tushare.pro", json={
            "api_name": api, "token": settings.tushare_token, "params": params, "fields": fields,
        })
        response.raise_for_status()
        payload = response.json()
    if payload.get("code") != 0:
        code = payload.get("code")
        raise RuntimeError(f"Tushare {api} 查询失败，错误码 {code if type(code) is int else 'unknown'}")
    data = payload["data"]
    return [dict(zip(data["fields"], row, strict=True)) for row in data["items"]]

"""The website supports mainland A-share securities only."""
import re
import unicodedata


def parse_a_share_code(code: str) -> tuple[str, str]:
    from app.services.security_entity_resolver import ts_code_for
    value = unicodedata.normalize("NFKC", str(code or "")).strip().upper()
    match = re.fullmatch(r"([0-9]{6})(?:\.(SH|SZ|BJ))?", value)
    if not match or (match[2] and ts_code_for("CN", match[1]) != value):
        raise ValueError("仅支持六位 A 股代码及其匹配的交易所后缀")
    return "CN", match[1]

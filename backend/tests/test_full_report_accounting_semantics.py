"""Real-run accounting misclassification must fail before model support review."""
import pytest

from app.services.full_report.accounting_semantics import impairment_gross_profit_mismatch

STATEMENT = "营业总成本 100 90\n资产减值损失 (8) (5)\n信用减值损失 (3) (2)\n营业利润 20 18"
ACTUAL_FAILURE = (
    "存货跌价计提和应收款坏账计提增加，体现出企业在资产端计提的减值准备"
    "对当期利润总额形成了更为显著的冲减作用，侵蚀了经营层面的报表毛利与利润转化。"
)


@pytest.mark.parametrize("text", [ACTUAL_FAILURE, "信用减值损失冲减了毛利。", "资产减值损失降低报表毛利。"])
def test_separately_presented_impairment_cannot_reduce_gross_profit(text: str) -> None:
    assert impairment_gross_profit_mismatch(text, [STATEMENT])


@pytest.mark.parametrize("text", [
    "资产减值损失冲减营业利润和利润总额。",
    "不能把信用减值损失认定为冲减毛利。",
    "信用减值损失并非直接减少毛利。",
    "营业成本增加侵蚀毛利。资产减值损失另行列示。",
    "质保成本重分类可能影响毛利的可比性。",
])
def test_correct_or_cautionary_explanations_remain_reviewable(text: str) -> None:
    assert not impairment_gross_profit_mismatch(text, [STATEMENT])


def test_unknown_layout_is_not_manufactured_as_separate_loss() -> None:
    assert not impairment_gross_profit_mismatch(ACTUAL_FAILURE, ["存货跌价准备说明"])


def test_real_failure_is_rejected_by_shared_publication_validator() -> None:
    from app.services.full_report.analysis_contracts import DraftClaim
    from app.services.full_report.analysis_validation import validate_claim

    explanation = "公司披露减值损失增加主要系存货跌价准备及坏账计提增加所致。"
    b = {
        "identity": {}, "facts": {}, "binding": {"pdf_sha256": "b" * 64},
        "units": [{"segments": [
            {"ref": "p4", "text": explanation, "page": 4, "block_id": "p4"},
            {"ref": "p8", "text": STATEMENT, "page": 8, "block_id": "p8"},
        ]}],
    }
    draft = DraftClaim(
        kind="judgment", text="减值计提增加影响当期利润。", reasoning=ACTUAL_FAILURE,
        limitations="但不能仅据计提推断现金已经流出。",
        citations=[{"ref": "p4", "quote": explanation}],
    )
    claim, errors = validate_claim(draft, b)
    assert claim is None
    assert "IMPAIRMENT_GROSS_PROFIT_CLASSIFICATION_MISMATCH" in errors

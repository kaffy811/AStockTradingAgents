from app.models.user import User                      # noqa: F401 — keeps ORM metadata populated
from app.models.analysis_report import AnalysisReport  # noqa: F401
from app.models.industry import IndustryMaster, StockIndustryMap  # noqa: F401
from app.models.industry_hot_stock import IndustryHotStockSnapshot  # noqa: F401
from app.models.company_announcement import CompanyAnnouncement  # noqa: F401
from app.models.shared_daily import SharedDailyBatch, SharedDailyQuote  # noqa: F401
from app.models.industry_publication import (  # noqa: F401
    IndustryCollectionRun, IndustryMembershipVersion, IndustryQuoteBatch, IndustryQuoteRow,
    IndustryPublication, IndustryPublicationHead, IndustryPublicationEvent,
)
from app.models.watchlist_item import WatchlistItem                  # noqa: F401
from app.models.stock_master import StockMaster                      # noqa: F401
from app.models.english_translation import EnglishTranslation        # noqa: F401
from app.models.data_coverage import (                               # noqa: F401
    DataCoverageSnapshot, ProviderErrorLog, MissingFieldQueue,
)
from app.models.company_v2_report_rag import ReportRagDocument, ReportRagChunk  # noqa: F401
from app.models.company_v2_financial_fusion_job import CompanyV2FinancialFusionJob  # noqa: F401
from app.models.company_v2_financial_fusion_worker_observation import CompanyV2FinancialFusionWorkerObservation  # noqa: F401
from app.models.full_report_evidence import ReportRevision, ReportEvidenceBuild, ReportPageArtifact, ReportSection  # noqa: F401
from app.models.full_report_review import EvidenceReviewRecord, EvidenceReviewRoleEvent  # noqa: F401
from app.models.full_report_analysis import FullAnalysisRun, FullAnalysisArtifact, FullAnalysisEvent, FullAnalysisQuota, FullAnalysisModelCall  # noqa: F401
from app.models.full_report_analysis import FullReportTemplateRelease  # noqa: F401
from app.models.full_report_analysis import FullAnalysisQuotaSettlement  # noqa: F401
from app.models.full_report_beta import FullAnalysisBetaAssessment, FullAnalysisBetaReleaseEvent  # noqa: F401
from app.models.full_report_user_job import FullAnalysisUserJob  # noqa: F401
from app.models.provider_budget import (ProviderAccount, ProviderCredential, ProviderBudgetPolicy,
                                       ProviderRequest, ProviderRequestOutcome, IndustryRunEvent)  # noqa: F401

"""Professional, two-person attestations bound to the current immutable build.

These are manual adjudications, never model approvals or inferred publication
history. Changing mappings/values still requires a new build and new signatures.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import PurePosixPath
from typing import Any, TYPE_CHECKING
from urllib.parse import urlsplit

from app.services.full_report.parser import digest
from app.services.full_report.review_contracts import ReviewRequest

if TYPE_CHECKING:
    from app.services.full_report.reviews import ReviewContext

ADJUDICATION_VERSION = 'g1-adjudication-v1'
DISPOSITIONS = {'section':'section_mapping_reviewed','alignment':'financial_alignment_reviewed',
                'publication':'publication_version_reviewed'}


def assessment_pack(context: ReviewContext, kind: str) -> dict[str, Any]:
    manifest = context.build.manifest
    material: dict[str, Any] = {'rule_version':ADJUDICATION_VERSION,'kind':kind,
                               'binding':context.binding.model_dump(mode='json')}
    if kind == 'section':
        material.update(sections=context.sections,page_inventory=manifest['page_inventory'],
                        page_assignments={str(n):p.section_id for n,p in context.pages.items()})
    elif kind == 'alignment':
        material.update(facts=manifest['facts'],key_field_coverage=manifest['key_field_coverage'],
                        financial_cell_provenance=manifest.get('financial_cell_provenance',[]),
                        conflicts=manifest.get('conflicts',[]))
    elif kind == 'publication':
        material.update(identity=context.revision.metadata_snapshot,original_url=context.revision.source_url,
                        archived_pdf_sha256=context.revision.sha256)
    else:
        from app.services.full_report.reviews import ReviewError
        raise ReviewError('REVIEW_TARGET_NOT_FOUND',404)
    return {'assessment':material,'assessment_sha256':digest(material),'required_disposition':DISPOSITIONS[kind],
            'required_checked_pages':sorted(p['physical_page'] for p in manifest['page_inventory']
                                            if p['classification']!='blank') if kind!='publication' else [1]}


def validate_assessment(context: ReviewContext, kind: str, request: ReviewRequest) -> None:
    from app.services.full_report.reviews import ReviewError
    pack = assessment_pack(context,kind)
    if (request.assessment_sha256 != pack['assessment_sha256'] or request.rule_version != ADJUDICATION_VERSION
            or request.disposition != DISPOSITIONS[kind]):
        raise ReviewError('REVIEW_ASSESSMENT_INPUT_CHANGED',422)
    if len(request.annotation.strip()) < 20:
        raise ReviewError('REVIEW_PROFESSIONAL_ANNOTATION_REQUIRED',422)
    if set(request.checked_pages) != set(pack['required_checked_pages']):
        raise ReviewError('REVIEW_FULL_COVERAGE_REQUIRED',422)
    # checked_pages validates all originals without imposing a 64-ref limit on long reports.
    required = pack['required_checked_pages']
    if not required or f'page:{required[0]}' not in request.evidence_refs:
        raise ReviewError('REVIEW_ORIGINAL_LOCATION_REQUIRED',422)
    if kind != 'publication' and request.publication_attestation is not None:
        raise ReviewError('REVIEW_ASSESSMENT_TARGET_MISMATCH',422)
    if kind == 'section':
        pages = context.build.manifest['page_inventory']
        content = [p for p in pages if p['classification']!='blank']
        sections = {s['section_id']:s for s in context.sections}
        if (not context.sections or any(p.get('section_id') in {None,'','unclassified'} for p in content)
                or any(p['classification']!='substantive' for p in content)
                or any(context.pages[p['physical_page']].section_id not in sections
                       or not (sections[context.pages[p['physical_page']].section_id]['page_start']<=p['physical_page']
                               <=sections[context.pages[p['physical_page']].section_id]['page_end']) for p in content)):
            raise ReviewError('REVIEW_SECTION_MAPPING_REBUILD_REQUIRED',422)
    elif kind == 'alignment':
        manifest = context.build.manifest
        if (not manifest['key_field_coverage']['items'] or any(r['status']!='covered' for r in manifest['key_field_coverage']['items'])
                or manifest.get('conflicts')):
            raise ReviewError('REVIEW_FINANCIAL_ALIGNMENT_REBUILD_REQUIRED',422)
    else:
        attestation = request.publication_attestation
        identity = context.revision.metadata_snapshot
        try:
            available = datetime.fromisoformat(identity['available_at'])
        except (KeyError,TypeError,ValueError):
            raise ReviewError('REVIEW_PUBLICATION_TIMESTAMP_UNCONFIRMED',422) from None
        if (attestation is None or attestation.confirmed_available_at.tzinfo is None
                or available.tzinfo is None or attestation.confirmed_available_at != available
                or attestation.original_url != context.revision.source_url
                or attestation.official_disclosure_id != PurePosixPath(urlsplit(context.revision.source_url).path).stem):
            raise ReviewError('REVIEW_PUBLICATION_ATTESTATION_REQUIRED',422)

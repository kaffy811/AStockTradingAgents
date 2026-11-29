export const BETA_POLICY_VERSION = 'ai_only_beta_v1'

export const assuranceStatusLabel = status => ({
  passed: '通过', partial: '部分通过', failed: '未通过', not_verified: '尚未验收',
}[status] || '尚未验收')

export function betaReady(assurance) {
  return assurance?.evaluation_policy_version === BETA_POLICY_VERSION &&
    assurance.assurance_mode === 'automated_only' && assurance.human_review_status === 'not_performed' &&
    assurance.beta_release_eligible === true && assurance.analysis_completion_status === 'complete' &&
    ['automated_data_status', 'automated_content_status', 'independent_ai_status', 'runtime_verification_status']
      .every(key => assurance[key] === 'passed')
}

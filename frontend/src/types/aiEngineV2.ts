export type TradingStatus = 'preopen'|'auction'|'continuous'|'break'|'closed'|'holiday'|'suspended'|'unknown'
export type Freshness = 'live_verified'|'delayed'|'eod_current'|'stale'|'unknown'
export type Completeness = 'complete'|'partial'|'unavailable'|'not_applicable'
export interface StandardDataPacket<T> {
  schema_version: 'standard_data_packet.v2'
  snapshot_id: string
  entity_id: string
  trade_date: string|null
  source_time: string|null
  fetch_time: string
  available_time: string
  as_of: string
  coverage_ratio: {valid:number;eligible:number;scope_label:string}
  trading_status: TradingStatus
  freshness: Freshness
  completeness: Completeness
  execution_status: 'queued'|'running'|'succeeded'|'failed'|'cancelled'
  answer_completeness: 'answered'|'partial'|'needs_clarification'|'unavailable'
  model_status: 'enabled'|'disabled'|'quota_limited'|'provider_error'
  degrade_reason: string[]
  evidence_refs: string[]
  source_revision: string
  data: T|null
}
export interface PageContext {
  entity_id: string|null
  snapshot_id: string|null
  filter_task_id: string|null
  explicitly_attached: boolean
}
export interface FactorFilter {
  factor:'return_20d'|'pe_ttm'|'close_above_ma20'|'large_order_net_5d'
  operator:'gt'|'ge'|'lt'|'le'
  value:string
}
export interface ScreenDSL {
  schema_version:'screen_dsl.v2'
  snapshot_id:string
  universe_version:string
  filters:FactorFilter[]
}

// Public answer and turn IDs are persisted canonical UUID strings. The
// envelope's turn_request_id is the DB run_id; Idempotency-Key is separate.
export type UUIDString = string
export interface AnswerEnvelope {
  schema_version:'assistant_delivery.v2'
  answer_id:UUIDString
  turn_request_id:UUIDString
  context_id:string
  proposal_hash:string
  renderer_version:string
  template_version:string
  blocks:{block_id:string;subject_id:string;text:string;evidence_refs:string[]}[]
  outcomes:{task_id:string;execution_state:string;fulfillment_state:string;reason_codes:string[]}[]
  coverage:{eligible:number;valid:number;industry_target:number;industry_valid:number;classification_version:string;universe_version:string;calculation_method:string}
  session_state:TradingStatus
  freshness:Freshness
  completeness:Completeness
  model_state:'enabled'|'disabled'|'quota_limited'|'provider_error'
  action_ids:string[]
}
export interface TurnStatus {
  run_id:UUIDString
  execution_status:'queued'|'running'|'succeeded'|'failed'|'cancelled'
  answer_completeness:'answered'|'partial'|'needs_clarification'|'unavailable'
  model_status:'enabled'|'disabled'|'quota_limited'|'provider_error'
  answer_id:UUIDString|null
  result:AnswerEnvelope|null
  last_seq:number
}

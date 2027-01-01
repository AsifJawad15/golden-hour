// The portal API's shapes, as agreed in docs/contracts.md, section 4.
// Codes that the server may extend stay `string`; lib/labels.ts turns them into words.

export type BankCode = string

export type Access = 'ACTIVE' | 'PENDING' | 'SUSPENDED'

export interface Me {
  id: string
  name: string
  email: string
  role: 'ADMIN' | 'OFFICER'
  bank: BankCode | null
  bank_name: string | null
  access: Access
}

// --- Cases -----------------------------------------------------------------------------

export interface CaseRow {
  id: string
  city_case_id: string | null
  run: string
  kind: string
  title: string
  status: string
  outcome: string | null
  band: string | null
  score: number | null
  urgent: boolean
  unsure_count: number
  stolen_amount: number
  frozen_amount: number
  cashed_out_amount: number
  banks: BankCode[]
  caller_bank: BankCode | null
  opened_at: string
  closed_at: string | null
  llm_cost_usd: number
}

export interface CaseMessage {
  id: string
  bank: BankCode
  customer_name: string | null
  text: string | null
  hidden_reason: string | null
  language: string | null
  claim_summary: string | null
  files: string[]
  at: string
}

export interface DocumentRef {
  id: string
  title: string | null
  /** False for another bank's rules, and in the admin panel, which has no library. */
  can_open: boolean
}

export interface CaseStep {
  id: number
  kind: string
  title: string
  detail: string
  reason: string
  result: string
  status: string
  bank: BankCode | null
  documents: DocumentRef[]
  evidence: string[]
  unsure: string[]
  city_at: string
  recorded_at: string
}

export interface ScoredReason {
  code: string
  points: number
  text: string
}

export interface CaseAccount {
  account_id: string
  bank: BankCode
  role: string
  band: string | null
  score: number | null
  stolen_resting: number
  reasons: ScoredReason[]
}

export interface MoneyNode {
  id: string
  label: string
  bank: BankCode | null
  role: string | null
  resting: number
  frozen: number
}

export interface MoneyEdge {
  id: string
  from: string
  to: string
  amount: number
  stolen_amount: number
  at: string
}

export interface MoneyMapData {
  nodes: MoneyNode[]
  edges: MoneyEdge[]
}

export interface FreezeRow {
  freeze_id: string
  case_id: string
  account_id: string
  bank: BankCode
  amount: number
  kind: string
  status: string
  basis: string | null
  basis_title: string | null
  basis_can_open: boolean
  created_at: string
  expires_at: string | null
}

export interface CaseLink {
  /** Null when the other case does not concern the reader's bank. */
  case_id: string | null
  title: string
  account_id: string
  visible: boolean
}

export type Verdict = 'SHOULD_FREEZE' | 'SHOULD_NOT_FREEZE'

export interface Correction {
  id: string
  account_id: string | null
  verdict: Verdict
  reason: string
  by: string
  at: string
}

export interface CorrectionUsed {
  reason: string
  verdict: string
  /** Null when that case does not concern the reader's bank. */
  from_case: string | null
  effect: string
}

export interface LlmCall {
  purpose: string
  model: string
  cost_usd: number
  latency_ms: number
  ok: boolean
  at: string
}

export interface CaseDetail extends CaseRow {
  /** The part of `frozen_amount` that a bank may still let go. */
  held_for_now: number
  summary: string
  unsure: string[]
  message_to_caller: string | null
  report_to_bank: string | null
  visibility_note: string | null
  messages: CaseMessage[]
  steps: CaseStep[]
  accounts: CaseAccount[]
  money_map: MoneyMapData
  freezes: FreezeRow[]
  links: CaseLink[]
  corrections: Correction[]
  corrections_used: CorrectionUsed[]
  llm: { cost_usd: number; calls: LlmCall[] }
}

/** A page of a long list. `next` is the cursor for the page after it. */
export interface Paged<T> {
  items: T[]
  next: string | null
}

export interface Items<T> {
  items: T[]
}

// --- Bank portal -------------------------------------------------------------------------

export interface PortalOverview {
  open_cases: number
  urgent_cases: number
  unsure_cases: number
  frozen_amount: number
  active_freezes: number
  recent: CaseRow[]
}

export interface BankDocument {
  document_id: string
  issuer: string
  title: string
  effective: string
  in_force: boolean
  /** Why the document is in force, or why not. */
  note: string
}

export interface BankDocumentBody extends BankDocument {
  body: string
}

export interface Notice {
  id: string
  title: string
  body: string
  created_at: string
  updated_at: string
  by: string
}

export interface SearchResults {
  cases: CaseRow[]
  accounts: { account_id: string; bank: BankCode; cases: number }[]
  /** `case_id` is null for a question that never became a case. */
  messages: { case_id: string | null; snippet: string; at: string }[]
  documents: BankDocument[]
  notices: Notice[]
}

// --- Admin panel -------------------------------------------------------------------------

export interface RunRow {
  id: string
  run: string
  status: string
  starts_at: string | null
  ends_at: string | null
  connected_banks: BankCode[]
  messages: number
  cases: number
  open_cases: number
  frozen_amount: number
  created_at: string
}

export interface AdminOverview {
  runs: RunRow[]
  totals: {
    messages: number
    cases: number
    open_cases: number
    frozen_amount: number
    failures: number
    llm_cost_usd: number
  }
  by_bank: {
    bank: BankCode
    name: string
    status: string
    cases: number
    frozen_amount: number
  }[]
}

export interface Officer {
  id: string
  name: string
  email: string
  status: string
  created_at: string
}

export interface BankTenant {
  bank: BankCode
  name: string
  status: string
  officers: Officer[]
}

export interface ActivityRow {
  at: string
  run: string
  bank: BankCode | null
  case_id: string | null
  title: string
  status: string
}

export interface FailureRow {
  at: string
  run: string | null
  where: string
  what: string
  attempts: number
  resolved: boolean
}

export interface CostLine {
  calls: number
  cost_usd: number
}

export interface Costs {
  total_usd: number
  calls: number
  by_model: (CostLine & { model: string; failed: number; input_tokens: number; output_tokens: number })[]
  by_purpose: (CostLine & { purpose: string })[]
  by_case: (CostLine & { case_id: string; title: string })[]
  shared_usd: number
}

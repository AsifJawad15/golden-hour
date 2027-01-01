// The only place that talks to the server. The session is an httpOnly cookie, so there is
// nothing here to store or send by hand. Every write carries a JSON content type, which the
// server requires and a plain HTML form on another site cannot fake.

import { errorText } from './labels'
import type {
  ActivityRow,
  AdminOverview,
  BankDocument,
  BankDocumentBody,
  BankTenant,
  CaseDetail,
  CaseRow,
  Correction,
  Costs,
  FailureRow,
  FreezeRow,
  Items,
  Me,
  Notice,
  Officer,
  Paged,
  PortalOverview,
  SearchResults,
  Verdict,
} from './types'

/** An answer that is not a success. `code` is the contract's fixed word, `status` is HTTP's. */
export class ApiError extends Error {
  readonly status: number
  readonly code: string

  /** `status` 0 means that no answer came at all. */
  constructor(status: number, code: string, message: string) {
    super(message)
    this.status = status
    this.code = code
  }
}

type Query = Record<string, string | null | undefined>

/** Adds the filters that are set to an address, safely encoded. */
function withQuery(path: string, query: Query = {}): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) if (value) params.set(key, value)
  const text = params.toString()
  return text ? `${path}?${text}` : path
}

/** Reads `{error, message}`; a proxy or a crash may answer with something else. */
async function toError(response: Response): Promise<ApiError> {
  const body: unknown = await response.json().catch(() => null)
  const fields = (typeof body === 'object' && body !== null ? body : {}) as Record<string, unknown>
  const code = typeof fields.error === 'string' ? fields.error : 'SERVER_ERROR'
  const message = typeof fields.message === 'string' ? fields.message : ''
  return new ApiError(response.status, code, errorText(code, message))
}

/** Sends one request and returns its JSON, or throws an ApiError with a sentence to show. */
async function request<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  let response: Response
  try {
    response = await fetch(path, {
      method,
      credentials: 'same-origin',
      signal: signal ?? null,
      headers: method === 'GET' ? { Accept: 'application/json' } : { 'Content-Type': 'application/json' },
      body: body === undefined ? (method === 'GET' ? null : '{}') : JSON.stringify(body),
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError(0, 'OFFLINE', 'No connection to the server.')
  }
  if (!response.ok) throw await toError(response)
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

/** A reading request. `signal` stops it when nobody waits for the answer any more. */
const get = <T>(path: string, signal?: AbortSignal) => request<T>('GET', path, undefined, signal)

/** Which side of the product a page belongs to. Both sides share the case pages. */
export type Side = 'portal' | 'admin'

export interface CaseFilter {
  status?: string | null
  attention?: string | null
  outcome?: string | null
  /** Only the admin chooses a bank; an officer's bank comes from the session. */
  bank?: string | null
  q?: string | null
}

export const api = {
  // Sign-in
  /** Who is signed in. */
  me: () => get<Me>('/api/auth/me'),
  /** Opens a session and sets its cookie. */
  login: (email: string, password: string) => request<Me>('POST', '/api/auth/login', { email, password }),
  /** Asks for access to a bank's portal. Does not sign in. */
  signup: (form: { bank: string; name: string; email: string; password: string }) =>
    request<{ access: string }>('POST', '/api/auth/signup', form),
  /** Ends the session on the server. */
  logout: () => request<void>('POST', '/api/auth/logout'),
  /** Changes one's own password and signs out all other browsers. */
  changePassword: (form: { current: string; new: string }) => request<void>('POST', '/api/auth/password', form),
  /** Admin: a new password for an officer who forgot theirs. It is shown only this once. */
  resetPassword: (id: string) =>
    request<{ password: string }>('POST', `/api/admin/users/${encodeURIComponent(id)}/reset-password`),

  // Both sides
  /** One page of cases. `cursor` comes from the page before it. */
  cases: (side: Side, filter: CaseFilter, cursor: string | null, signal?: AbortSignal) =>
    get<Paged<CaseRow>>(withQuery(`/api/${side}/cases`, { ...filter, cursor }), signal),
  /** Everything recorded about one case. */
  case: (side: Side, id: string, signal?: AbortSignal) =>
    get<CaseDetail>(`/api/${side}/cases/${encodeURIComponent(id)}`, signal),
  /** Looks in cases, accounts, messages, documents and notices at once. */
  search: (side: Side, q: string, signal?: AbortSignal) =>
    get<SearchResults>(withQuery(`/api/${side}/search`, { q }), signal),

  // Bank portal
  /** The numbers and newest cases of the officer's own bank. */
  overview: (signal?: AbortSignal) => get<PortalOverview>('/api/portal/overview', signal),
  /** Says that a decision was wrong, and why. */
  correct: (caseId: string, form: { account_id: string | null; verdict: Verdict; reason: string }) =>
    request<Correction>('POST', `/api/portal/cases/${encodeURIComponent(caseId)}/corrections`, form),
  /** Freezes at the own bank. */
  freezes: (status: string | null, signal?: AbortSignal) =>
    get<Items<FreezeRow>>(withQuery('/api/portal/freezes', { status }), signal),
  /** Documents of the own bank and the city, without their text. */
  documents: (q: string | null, signal?: AbortSignal) =>
    get<Items<BankDocument>>(withQuery('/api/portal/documents', { q }), signal),
  /** One document with its text. With a case, the version that counted in the night of it. */
  document: (id: string, caseId: string | null, signal?: AbortSignal) =>
    get<BankDocumentBody>(withQuery(`/api/portal/documents/${encodeURIComponent(id)}`, { case: caseId }), signal),
  /** The bank's own notices. */
  notices: (signal?: AbortSignal) => get<Items<Notice>>('/api/portal/notices', signal),
  /** Adds a notice. */
  addNotice: (form: { title: string; body: string }) => request<Notice>('POST', '/api/portal/notices', form),
  /** Replaces the title and text of a notice. */
  editNotice: (id: string, form: { title: string; body: string }) =>
    request<Notice>('PUT', `/api/portal/notices/${encodeURIComponent(id)}`, form),
  /** Removes a notice; the AI stops using it. */
  removeNotice: (id: string) => request<void>('DELETE', `/api/portal/notices/${encodeURIComponent(id)}`),

  // Admin panel
  /** Totals, runs and banks. */
  adminOverview: (signal?: AbortSignal) => get<AdminOverview>('/api/admin/overview', signal),
  /** The five banks and their officers. */
  banks: (signal?: AbortSignal) => get<Items<BankTenant>>('/api/admin/banks', signal),
  /** Opens or closes a bank's portal. */
  setBank: (bank: string, action: 'approve' | 'suspend') =>
    request<BankTenant>('POST', `/api/admin/banks/${encodeURIComponent(bank)}/${action}`),
  /** Lets one officer in, or locks them out. */
  setOfficer: (id: string, action: 'approve' | 'suspend') =>
    request<Officer>('POST', `/api/admin/users/${encodeURIComponent(id)}/${action}`),
  /** Steps of all cases, newest first. */
  activity: (bank: string | null, cursor: string | null, signal?: AbortSignal) =>
    get<Paged<ActivityRow>>(withQuery('/api/admin/activity', { bank, cursor }), signal),
  /** What went wrong, and whether it is settled. */
  failures: (signal?: AbortSignal) => get<Items<FailureRow>>('/api/admin/failures', signal),
  /** What the language models cost. */
  costs: (signal?: AbortSignal) => get<Costs>('/api/admin/costs', signal),
}

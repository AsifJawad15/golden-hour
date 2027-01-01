// Every code the server sends, in plain words. Screens never show a raw code: an unknown
// one is turned into readable text by `words`, so a new code degrades gently.

/** What a status means for the reader. Each tone has a colour, and always travels with text. */
export type Tone = 'plain' | 'blue' | 'red' | 'amber' | 'green'

export interface Label {
  text: string
  tone: Tone
}

type LabelTable = Record<string, Label>

/** FREEZE_ENDED -> "Freeze ended" */
export function words(code: string): string {
  const text = code.replaceAll('_', ' ').toLowerCase()
  return text.charAt(0).toUpperCase() + text.slice(1)
}

/** Looks a code up. A missing one and an unknown one both still give readable text. */
function pick(table: LabelTable, code: string | null | undefined, missing = 'Not recorded'): Label {
  if (!code) return { text: missing, tone: 'plain' }
  return table[code] ?? { text: words(code), tone: 'plain' }
}

// --- Banks ---------------------------------------------------------------------------------

/** The five banks of the city. Sign-up needs them before anybody is signed in. */
export const BANKS: { code: string; name: string }[] = [
  { code: 'BCB', name: 'Byte City Bank' },
  { code: 'DOEL', name: 'Doel Wallet' },
  { code: 'NEON', name: 'Neon Bank' },
  { code: 'OHB', name: 'Old Harbour Bank' },
  { code: 'SKY', name: 'Skyline Bank' },
]

/** A bank's full name. The city itself also issues documents. */
export function bankName(code: string | null | undefined): string {
  if (!code) return 'Unknown bank'
  if (code === 'CITY') return 'The city'
  return BANKS.find((bank) => bank.code === code)?.name ?? code
}

const TENANT: LabelTable = {
  NONE: { text: 'Not signed up', tone: 'plain' },
  PENDING: { text: 'Waiting for approval', tone: 'amber' },
  APPROVED: { text: 'Approved', tone: 'green' },
  ACTIVE: { text: 'Approved', tone: 'green' },
  SUSPENDED: { text: 'Suspended', tone: 'red' },
}
/** Whether a bank or an officer may use the portal. */
export const accessLabel = (code: string) => pick(TENANT, code)

// --- Cases ---------------------------------------------------------------------------------

/** What a case is about. */
export const caseKind = (code: string) =>
  ({
    THEFT: 'Theft report',
    RELEASE: 'Asks to release a freeze',
    OTHER: 'Other matter',
  })[code] ?? words(code)

export const OUTCOMES: LabelTable = {
  RECOVERED: { text: 'Recovered', tone: 'green' },
  PARTIAL: { text: 'Partly recovered', tone: 'blue' },
  LOST: { text: 'Lost', tone: 'red' },
  REJECTED: { text: 'Report rejected', tone: 'plain' },
  DUPLICATE: { text: 'Same as another case', tone: 'plain' },
  RELEASED: { text: 'Freeze released', tone: 'green' },
  RELEASE_REFUSED: { text: 'Release refused', tone: 'plain' },
}

/** One label for where a case stands: its outcome once closed, otherwise "Open". */
export function caseState(row: { status: string; outcome: string | null }): Label {
  if (row.outcome) return pick(OUTCOMES, row.outcome)
  return row.status === 'CLOSED' ? { text: 'Closed', tone: 'plain' } : { text: 'Open', tone: 'blue' }
}

const BANDS: LabelTable = {
  HIGH: { text: 'Strong signs of theft', tone: 'red' },
  MIDDLE: { text: 'Not sure', tone: 'amber' },
  LOW: { text: 'Looks honest', tone: 'green' },
}
/** How sure the system is, as a short tag. */
export const bandLabel = (code: string | null) => pick(BANDS, code, 'Not judged yet')

interface Judged {
  kind: string
  outcome: string | null
  band: string | null
  score: number | null
}

/** What the system made of a case, in the words of its kind. Only thefts have bands. */
export function judgement(row: Judged): Label {
  if (row.kind === 'RELEASE') {
    if (row.outcome === 'RELEASED') return { text: 'The freeze was wrong', tone: 'green' }
    if (row.outcome === 'RELEASE_REFUSED') return { text: 'The explanation does not fit', tone: 'amber' }
    return { text: 'Being checked', tone: 'blue' }
  }
  if (row.kind === 'OTHER') {
    return row.outcome ? { text: 'Identity checked', tone: 'plain' } : { text: 'Checking who is asking', tone: 'blue' }
  }
  if (!row.band && row.outcome) return { text: 'Closed without a judgement', tone: 'plain' }
  return bandLabel(row.band)
}

/** The sentence under the judgement. */
export function judgementSentence(row: Judged): string {
  if (row.kind === 'RELEASE') {
    if (row.outcome === 'RELEASED') return 'The bank records support what the owner said about the money.'
    if (row.outcome === 'RELEASE_REFUSED') {
      return 'The owner\u2019s words and the bank records disagree. The steps below show each point.'
    }
    return 'Owning the account is not enough. The story of the money must fit the records.'
  }
  if (row.kind === 'OTHER') return 'Details of an account are only for its owner.'
  if (!row.band && row.outcome) return 'The case ended before any account had to be judged.'
  return bandSentence(row.band)
}

/** The points behind it. A request to lift a freeze is weighed for and against, around zero. */
export function judgementPoints({ kind, score }: Judged): string | null {
  if (score === null || kind === 'OTHER') return null
  if (kind !== 'RELEASE') return `${score} of 100 points`
  return `${score > 0 ? '+' : ''}${score} points, 30 would lift the freeze`
}

/** How sure the system was about the case as a whole, as a sentence. */
export function bandSentence(code: string | null): string {
  switch (code) {
    case 'HIGH':
      return 'Judged very likely to be theft.'
    case 'MIDDLE':
      return 'The system could not tell theft from an honest payment.'
    case 'LOW':
      return 'Judged likely to be an honest payment.'
    default:
      return 'The system has not judged this case yet.'
  }
}

const ROLES: LabelTable = {
  VICTIM: { text: 'Lost the money', tone: 'plain' },
  SUSPECT: { text: 'Suspected', tone: 'red' },
  INNOCENT: { text: 'Not suspected', tone: 'green' },
  OTHER: { text: 'Received money', tone: 'plain' },
}
/** The part an account played in a case. When nothing was stolen, the "victim" simply paid. */
export const roleLabel = (code: string | null, nothingStolen = false): Label =>
  nothingStolen && code === 'VICTIM' ? { text: 'Paid', tone: 'plain' } : pick(ROLES, code, 'Received money')

// --- Steps ---------------------------------------------------------------------------------

/** Step kinds in the order a case usually meets them; the filter follows this order. */
export const STEP_KINDS: Record<string, string> = {
  MESSAGE: 'Message',
  LOOKUP: 'Bank record checked',
  TRACE: 'Money followed',
  ASSESSMENT: 'Account judged',
  RULE: 'Bank rule applied',
  DECISION: 'Decision',
  ACTION: 'Request sent',
  RESULT: 'Answer received',
  LINK: 'Cases linked',
  CLOSE: 'Case closed',
}
/** What sort of step this was. */
export const stepKind = (code: string) => STEP_KINDS[code] ?? words(code)

/** A step's result is a sentence that may still hold the code of an outcome or a certainty. */
export const stepResult = (text: string) =>
  text.replaceAll(/\b[A-Z]+(?:_[A-Z]+)*\b/g, (code) => (OUTCOMES[code] ?? BANDS[code])?.text ?? code)

const STEP_STATUS: LabelTable = {
  OK: { text: 'Done', tone: 'plain' },
  WAITING: { text: 'Waiting for an answer', tone: 'blue' },
  FAILED: { text: 'Failed', tone: 'red' },
  UNSURE: { text: 'Not sure', tone: 'amber' },
}
/** How a step ended. */
export const stepStatus = (code: string) => pick(STEP_STATUS, code)

// --- Freezes ---------------------------------------------------------------------------------

/** Temporary freezes run out by themselves; permanent ones don't. */
export const freezeKind = (code: string) =>
  ({ TEMPORARY: 'Temporary freeze', PERMANENT: 'Permanent freeze' })[code] ?? words(code)

export const FREEZE_STATUS: LabelTable = {
  STARTING: { text: 'Starting', tone: 'blue' },
  ACTIVE: { text: 'In force', tone: 'blue' },
  UNDER_REVIEW: { text: 'Under review', tone: 'amber' },
  LAPSED: { text: 'Ran out', tone: 'plain' },
  RELEASED: { text: 'Released', tone: 'green' },
}
/** Where a freeze stands. */
export const freezeStatus = (code: string) => pick(FREEZE_STATUS, code)

/** Money is only held while a freeze is in one of these states. */
export const HOLDING = new Set(['STARTING', 'ACTIVE', 'UNDER_REVIEW'])

/** What an officer says should have happened. */
export const verdictLabel = (code: string) =>
  ({
    SHOULD_FREEZE: 'Should have been frozen',
    SHOULD_NOT_FREEZE: 'Should not have been frozen',
  })[code] ?? words(code)

// --- Messages and language models --------------------------------------------------------------

const LANGUAGES: Record<string, string> = {
  BANGLA: 'Bangla',
  BANGLISH: 'Bangla in Latin letters',
  ENGLISH: 'English',
}
/** The language a caller wrote in, or null when it is not known. */
export const languageName = (code: string | null) => (code ? (LANGUAGES[code] ?? words(code)) : null)

/** What a language model was asked to do. */
export const llmPurpose = (code: string) =>
  ({
    READ_MESSAGE: 'Reading a message',
    READ_FILE: 'Reading a file',
    JUDGE_STORY: 'Weighing the story',
    ANSWER: 'Answering a question',
    READ_RULE: 'Reading a bank document',
  })[code] ?? words(code)

/** Which part of the service a failure happened in. */
export const failurePlace = (code: string) =>
  ({
    EVENT: 'Handling an event from the city',
    ACTION: 'Asking a bank or a caller',
    REFUSAL: 'A bank said no',
    MODEL_CALL: 'Calling a language model',
  })[code] ?? words(code)

/** What failed is written for our own log, so it can hold codes in the middle of a sentence. */
const CODES: Record<string, string> = {
  MESSAGE: 'Message from a customer',
  CALLER_UPDATE: 'Answer from a caller',
  ACTION_RESULT: 'Answer from a bank',
  RULE_CHANGE: 'Change of a bank rule',
  TRANSFER_SEEN: 'Transfer on a watched account',
  FREEZE_LAPSED: 'Freeze that ran out',
  RUN_STARTED: 'Start of a run',
  RUN_ENDED: 'End of a run',
  BANK_JOINED: 'Bank joining',
  CONNECTION_CHECK: 'Connection check',
  REQUEST_FREEZE: 'Request for a freeze',
  CONFIRM_FREEZE: 'Request for a permanent freeze',
  RELEASE_FREEZE: 'Release of a freeze',
  ASK_CALLER: 'Question to the caller',
  WATCH_ACCOUNT: 'Watching an account',
  ESCALATE: 'Request for approval',
  SEND_CODE: 'Sending a one-time code',
  LIST_REQUESTS: 'Checking earlier requests',
}
/**
 * Replaces the codes inside a sentence with words. A short word in capitals, such as HTTP, stays.
 */
export const withoutCodes = (text: string) =>
  text.replaceAll(/\b[A-Z]{3,}(?:_[A-Z]+)*\b/g, (code) => {
    if (code in CODES) return CODES[code] ?? code
    const purpose = llmPurpose(code)
    return code.includes('_') || purpose !== words(code) ? purpose : code
  })

const RUN_STATUS: LabelTable = {
  JOINING: { text: 'Banks are joining', tone: 'plain' },
  RUNNING: { text: 'Running now', tone: 'blue' },
  ENDED: { text: 'Ended', tone: 'plain' },
}
/** Whether a run is starting, running or over. */
export const runStatus = (code: string) => pick(RUN_STATUS, code)

// --- Errors ------------------------------------------------------------------------------------

/** What went wrong and what to do next. Codes not listed here keep the server's own sentence. */
const ERRORS: Record<string, string> = {
  BAD_LOGIN: 'Email or password is wrong.',
  TOO_MANY_TRIES: 'Too many tries. Wait a few minutes, then sign in again.',
  SIGNED_OUT: 'You are signed out. Please sign in again.',
  EMAIL_TAKEN: 'Somebody already asked for access with this email. Sign in, or use another email.',
  ACCESS_PENDING: 'Your access is waiting for approval.',
  ACCESS_SUSPENDED: 'Your access is suspended.',
  FORBIDDEN: 'Your account may not open this page.',
  INVALID_INPUT: 'Something you entered is missing, too long or not in the right form. Check it and try again.',
  NOT_YOUR_ACCOUNT: 'You can only correct decisions about accounts at your own bank.',
  BAD_CURSOR: 'The list has changed. Reload the page to start from the top.',
  TOO_LARGE: 'This text is too long to send. Please shorten it.',
  JSON_ONLY: 'This page is out of date. Reload it and try again.',
  FOREIGN_ORIGIN: 'This request did not come from Golden Hour. Open the portal at its usual address.',
}

/** The sentence to show for an error, always one a person can act on. */
export const errorText = (code: string, fromServer: string): string =>
  ERRORS[code] ?? (fromServer || 'The server could not answer. Try again in a moment.')

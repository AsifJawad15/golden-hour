// Why each account was suspected or left alone: the signs for and against, with their points.

import { Empty } from '../../components/States'
import { Tag } from '../../components/Tag'
import { Ref } from '../../components/Text'
import { taka } from '../../lib/format'
import { bandLabel, bankName, roleLabel } from '../../lib/labels'
import type { CaseAccount, CaseDetail, ScoredReason } from '../../lib/types'
import { accountAnchor } from './accountAnchor'
import { nothingStolen, receivedBy } from './story'

/** The accounts of a case, the victim's first as the server sorts them. */
export function Accounts({ detail }: { detail: CaseDetail }) {
  const { accounts } = detail
  if (accounts.length === 0) return <Empty title="No account judged yet" />
  return (
    <ul className="divide-y divide-line rounded-md border border-line bg-surface">
      {accounts.map((account) => (
        <AccountView key={account.account_id} account={account} detail={detail} />
      ))}
    </ul>
  )
}

/** One account: whose bank, what we concluded, and the signs behind it, strongest first. */
function AccountView({ account, detail }: { account: CaseAccount; detail: CaseDetail }) {
  const honestPayment = nothingStolen(detail)
  const victim = account.role === 'VICTIM'
  const byWeight = [...account.reasons].sort((a, b) => Math.abs(b.points) - Math.abs(a.points))
  const signsFor = byWeight.filter((reason) => reason.points > 0)
  const signsAgainst = byWeight.filter((reason) => reason.points <= 0)
  return (
    <li id={accountAnchor(account.account_id)} className="p-4 target:bg-blue-soft sm:px-6">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
        <h3 className="text-base font-medium">
          <Ref>{account.account_id}</Ref>
        </h3>
        <span className="text-muted">{bankName(account.bank)}</span>
        <Tag label={roleLabel(account.role, honestPayment)} />
        {!victim && <span>{bandLabel(account.band).text}</span>}
        {account.score !== null && <span className="text-muted">{account.score} of 100 points</span>}
        <MoneyHere account={account} detail={detail} />
      </div>
      {account.reasons.length > 0 ? (
        <div className="mt-3 grid gap-x-10 gap-y-4 lg:grid-cols-2">
          <Signs title="Signs of theft" none="None found." reasons={signsFor} />
          <Signs title="Signs against theft" none="None found." reasons={signsAgainst} />
        </div>
      ) : (
        <p className="mt-2 text-sm text-muted">
          {victim ? (honestPayment ? 'The payment came from this account.' : 'The money was taken from this account.') : 'No scored signs recorded for this account.'}
        </p>
      )}
    </li>
  )
}

/**
 * The money of this case in the account. Only a suspect holds "stolen money". An honest
 * account was paid, and calling that stolen would accuse its owner.
 */
function MoneyHere({ account, detail }: { account: CaseAccount; detail: CaseDetail }) {
  if (account.role === 'VICTIM') return null
  const honest = account.role === 'INNOCENT' || nothingStolen(detail)
  const amount = honest
    ? (receivedBy(detail.money_map, account.account_id) ?? account.stolen_resting)
    : account.stolen_resting
  if (amount === 0) return null
  return (
    <span className="sm:ml-auto">{honest ? `Received ${taka(amount)}` : `${taka(amount)} of stolen money there`}</span>
  )
}

/** One side of the scale, for or against, with the points of each sign. */
function Signs({ title, none, reasons }: { title: string; none: string; reasons: ScoredReason[] }) {
  return (
    <div>
      <h4 className="text-sm font-medium text-muted">{title}</h4>
      {reasons.length === 0 ? (
        <p className="mt-1 text-muted">{none}</p>
      ) : (
        <ul className="mt-1 space-y-1.5">
          {reasons.map((reason) => (
            <li key={`${reason.code} ${reason.text}`} className="grid grid-cols-[3rem_1fr] gap-2">
              <span className={`text-right font-semibold ${reason.points > 0 ? 'text-red' : reason.points < 0 ? 'text-green' : 'text-muted'}`}>
                {points(reason.points)}
              </span>
              <span className="wrap-anywhere">{reason.text}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

/** A real minus sign lines up with the plus. */
const points = (value: number) => (value > 0 ? `+${value}` : value < 0 ? `\u2212${-value}` : '0')

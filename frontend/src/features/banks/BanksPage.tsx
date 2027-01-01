// Which banks may use the portal, and who at each bank. Both need approval: the bank as a
// subscriber, and every officer as a person.

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { Button } from '../../components/Button'
import { FormError } from '../../components/Field'
import { Modal } from '../../components/Modal'
import { Page } from '../../components/Page'
import { Loaded } from '../../components/States'
import { Tag } from '../../components/Tag'
import { CityTime } from '../../components/Text'
import { api } from '../../lib/api'
import { plural } from '../../lib/format'
import { accessLabel } from '../../lib/labels'
import { LIVE_MS } from '../../lib/queries'
import type { BankTenant, Officer } from '../../lib/types'

/** True for an officer nobody has approved yet. */
const isWaiting = (officer: Officer) => officer.status === 'PENDING'

/** All five banks, with the number of officers who wait on top. */
export function BanksPage() {
  const banks = useQuery({
    queryKey: ['banks'],
    queryFn: ({ signal }) => api.banks(signal),
    refetchInterval: LIVE_MS,
  })
  return (
    <Page
      title="Banks"
      intro="Approval opens a bank's portal. Suspending closes the portal only; the system keeps working on the bank's cases."
      live={banks}
    >
      <Loaded query={banks}>
        {({ items }) => {
          const waiting = items.flatMap((bank) => bank.officers).filter(isWaiting).length
          return (
            <div className="space-y-4">
              <p className={waiting > 0 ? 'font-medium text-amber' : 'text-muted'}>
                {waiting > 0 ? `${plural(waiting, 'officer')} waiting for approval` : 'No officer is waiting for approval'}
              </p>
              <ul className="space-y-4">
                {items.map((bank) => (
                  <BankView key={bank.bank} bank={bank} />
                ))}
              </ul>
            </div>
          )
        }}
      </Loaded>
    </Page>
  )
}

/**
 * One bank: its own approval, then its officers. Approving the bank also lets in those who wait
 * now, and the button says so.
 */
function BankView({ bank }: { bank: BankTenant }) {
  const waiting = bank.officers.filter(isWaiting).length
  const open = bank.status === 'APPROVED'
  return (
    <li className="rounded-md border border-line bg-surface">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3 p-4 sm:px-6">
        <h2 className="text-lg font-semibold">{bank.name}</h2>
        <Tag label={accessLabel(bank.status)} />
        <div className="ml-auto">
          <AccessButton
            name={bank.name}
            open={open}
            approveLabel={waiting > 0 ? `Approve with ${plural(waiting, 'waiting officer')}` : 'Approve bank'}
            suspendLabel="Suspend bank"
            warning="All its officers lose access at once. The system keeps working on the bank's cases as before."
            run={(action) => api.setBank(bank.bank, action)}
          />
        </div>
      </div>
      {bank.officers.length > 0 ? (
        <ul className="divide-y divide-line border-t border-line">
          {bank.officers.map((officer) => (
            <li key={officer.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 sm:px-6">
              <div className="min-w-0 grow basis-56">
                <p className="font-medium wrap-anywhere">{officer.name}</p>
                <p className="text-sm wrap-anywhere text-muted">
                  {officer.email}, asked <CityTime iso={officer.created_at} withDay ours />
                </p>
              </div>
              <div className="flex items-center gap-3">
                {officer.status === 'APPROVED' && !open && (
                  <span className="text-sm text-muted">No access until the bank is approved</span>
                )}
                <Tag label={accessLabel(officer.status)} />
                <AccessButton
                  name={officer.name}
                  open={officer.status === 'APPROVED'}
                  approveLabel="Approve"
                  suspendLabel="Suspend"
                  warning="This officer is signed out and cannot see any case until you approve them again."
                  run={(action) => api.setOfficer(officer.id, action)}
                />
              </div>
            </li>
          ))}
        </ul>
      ) : (
        <p className="border-t border-line px-4 py-3 text-muted sm:px-6">Nobody from this bank has asked for access.</p>
      )}
    </li>
  )
}

interface AccessButtonProps {
  name: string
  open: boolean
  approveLabel: ReactNode
  suspendLabel: string
  warning: string
  run: (action: 'approve' | 'suspend') => Promise<unknown>
}

/** Approving is one click. Suspending locks people out, so it asks first. */
function AccessButton({ name, open, approveLabel, suspendLabel, warning, run }: AccessButtonProps) {
  const queryClient = useQueryClient()
  const [asking, setAsking] = useState(false)
  const change = useMutation({
    mutationFn: run,
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['banks'] })
      setAsking(false)
    },
  })
  return (
    <>
      {open ? (
        <Button look="quiet" aria-label={`${suspendLabel}: ${name}`} onClick={() => setAsking(true)}>
          {suspendLabel}
        </Button>
      ) : (
        <Button busy={change.isPending} onClick={() => change.mutate('approve')}>
          {approveLabel}
        </Button>
      )}
      {!asking && change.error && <FormError message={change.error.message} />}
      {asking && (
        <Modal title={`Suspend ${name}?`} onClose={() => setAsking(false)}>
          <p>{warning}</p>
          <div className="mt-4">
            <FormError message={change.error?.message} />
          </div>
          <div className="mt-4 flex justify-end gap-2">
            <Button look="quiet" autoFocus onClick={() => setAsking(false)}>
              Keep access
            </Button>
            <Button look="danger" busy={change.isPending} onClick={() => change.mutate('suspend')}>
              {change.isPending ? 'Suspending' : 'Suspend'}
            </Button>
          </div>
        </Modal>
      )}
    </>
  )
}

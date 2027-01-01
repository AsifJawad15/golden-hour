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
            approveLabel={approveBankLabel(bank.status, waiting)}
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
                <ResetButton officer={officer} />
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

/** A new password for an officer who forgot theirs. It is shown once, to be read out to them. */
function ResetButton({ officer }: { officer: Officer }) {
  const [asking, setAsking] = useState(false)
  const reset = useMutation({ mutationFn: () => api.resetPassword(officer.id) })

  /** Forgets the password as well, so that it can't be seen again. */
  function close() {
    setAsking(false)
    reset.reset()
  }

  return (
    <>
      <Button look="quiet" aria-label={`Reset password: ${officer.name}`} onClick={() => setAsking(true)}>
        Reset password
      </Button>
      {asking && (
        <Modal title={reset.data ? `New password for ${officer.name}` : `Reset password of ${officer.name}?`} onClose={close}>
          {reset.data ? (
            <div role="status" className="space-y-3">
              <p className="rounded-sm bg-sunken px-3 py-2 font-mono text-lg select-all wrap-anywhere">{reset.data.password}</p>
              <p>You see it only this once. Tell it to the officer, who should change it after signing in.</p>
              <div className="flex justify-end">
                <Button onClick={close}>Done</Button>
              </div>
            </div>
          ) : (
            <>
              <p>Make sure that you are talking to this officer. The old password stops working and they are signed out.</p>
              <div className="mt-4">
                <FormError message={reset.error?.message} />
              </div>
              <div className="mt-4 flex justify-end gap-2">
                <Button look="quiet" autoFocus onClick={close}>
                  Cancel
                </Button>
                <Button busy={reset.isPending} onClick={() => reset.mutate()}>
                  {reset.isPending ? 'Working' : 'Make a new password'}
                </Button>
              </div>
            </>
          )}
        </Modal>
      )}
    </>
  )
}

/** Says what the click does. Opening a suspended bank again lets in nobody new. */
function approveBankLabel(status: string, waiting: number): string {
  if (status === 'SUSPENDED') return 'Open portal again'
  return waiting > 0 ? `Approve with ${plural(waiting, 'waiting officer')}` : 'Approve bank'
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

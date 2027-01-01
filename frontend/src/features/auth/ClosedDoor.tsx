// Shown to an officer who is signed in but may not see anything: not approved yet, or suspended.
// useMe keeps asking, so the portal opens without a reload once access is given.

import { Button } from '../../components/Button'
import { useSignOut } from '../../app/useSignOut'
import type { Me } from '../../lib/types'
import { AuthFrame } from './AuthFrame'

/** Explains why the portal is closed to this officer, and lets them sign out. */
export function ClosedDoor({ me }: { me: Me }) {
  const signOut = useSignOut()
  const waiting = me.access === 'PENDING'
  return (
    <AuthFrame title={waiting ? 'Waiting for approval' : 'Access suspended'}>
      <div role="status" className="space-y-3">
        {waiting ? (
          <>
            <p>
              An administrator still has to approve your access{me.bank_name && ` for ${me.bank_name}`}. You can leave
              this page open. It opens by itself once you are approved.
            </p>
            <p className="text-muted">The system already works on every case, whether or not your portal is open.</p>
          </>
        ) : (
          <>
            <p>An administrator has closed the portal for {me.bank_name ?? 'you'}. You cannot see cases or freezes.</p>
            <p className="text-muted">
              Cases are still handled as before. Ask your Golden Hour contact if you think this is a mistake.
            </p>
          </>
        )}
      </div>
      <p className="mt-5 text-sm text-muted">Signed in as {me.email}</p>
      <Button look="quiet" className="mt-3" busy={signOut.isPending} onClick={() => signOut.mutate()}>
        Sign out
      </Button>
    </AuthFrame>
  )
}

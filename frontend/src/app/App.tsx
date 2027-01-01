// Who may see what page. The server enforces access on every request; this only decides
// which screen makes sense: sign in, wait for approval, the bank portal or the admin panel.

import { Navigate, Route, Routes } from 'react-router'
import { Failed, Loading } from '../components/States'
import { AdminOverviewPage } from '../features/admin/AdminOverviewPage'
import { FailuresPage } from '../features/admin/FailuresPage'
import { ClosedDoor } from '../features/auth/ClosedDoor'
import { SignInPage } from '../features/auth/SignInPage'
import { SignUpPage } from '../features/auth/SignUpPage'
import { useMe } from '../features/auth/useMe'
import { BanksPage } from '../features/banks/BanksPage'
import { CasePage } from '../features/cases/CasePage'
import { CasesPage } from '../features/cases/CasesPage'
import { OverviewPage } from '../features/cases/OverviewPage'
import { CostsPage } from '../features/costs/CostsPage'
import { DocumentPage } from '../features/documents/DocumentPage'
import { DocumentsPage } from '../features/documents/DocumentsPage'
import { FreezesPage } from '../features/freezes/FreezesPage'
import { NoticesPage } from '../features/notices/NoticesPage'
import { ApiError } from '../lib/api'
import type { Me } from '../lib/types'
import { AppShell } from './AppShell'
import { NotFoundPage } from './NotFoundPage'
import { ADMIN, PORTAL } from './panel'

/** Picks one of four worlds: signed out, waiting or suspended, bank portal, admin panel. */
export function App() {
  const me = useMe()
  const signedOut = me.error instanceof ApiError && me.error.status === 401

  if (signedOut) return <SignedOutRoutes />
  if (me.data) return me.data.access === 'ACTIVE' ? <SignedInRoutes me={me.data} /> : <ClosedDoor me={me.data} />
  return (
    <main className="mx-auto max-w-md px-4 py-24">
      {me.error ? <Failed error={me.error} onRetry={() => void me.refetch()} /> : <Loading lines={3} />}
    </main>
  )
}

/**
 * Sign-up has its own address; every other address shows sign-in and is kept, so signing in leads
 * to the page that was wanted.
 */
function SignedOutRoutes() {
  return (
    <Routes>
      <Route path="/signup" element={<SignUpPage />} />
      <Route path="*" element={<SignInPage />} />
    </Routes>
  )
}

/** All pages of both sides. Officers who try an admin address are sent to their own portal. */
function SignedInRoutes({ me }: { me: Me }) {
  const isAdmin = me.role === 'ADMIN'
  return (
    <Routes>
      <Route path="/signup" element={<Navigate to="/" replace />} />

      <Route path="/admin" element={isAdmin ? <AppShell me={me} panel={ADMIN} /> : <Navigate to="/" replace />}>
        <Route index element={<AdminOverviewPage />} />
        <Route path="banks" element={<BanksPage />} />
        <Route path="cases" element={<CasesPage />} />
        <Route path="cases/:id" element={<CasePage />} />
        <Route path="costs" element={<CostsPage />} />
        <Route path="failures" element={<FailuresPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>

      {/* The bank portal belongs to banks, so an admin who lands there is taken to their panel. */}
      <Route element={isAdmin ? <Navigate to="/admin" replace /> : <AppShell me={me} panel={PORTAL} />}>
        <Route index element={<OverviewPage />} />
        <Route path="cases" element={<CasesPage />} />
        <Route path="cases/:id" element={<CasePage />} />
        <Route path="freezes" element={<FreezesPage />} />
        <Route path="documents" element={<DocumentsPage />} />
        <Route path="documents/:id" element={<DocumentPage />} />
        <Route path="notices" element={<NoticesPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  )
}

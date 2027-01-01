// The frame around every signed-in page: brand, navigation, search, theme and account.
// One bar on top instead of a sidebar, because the money map needs the width.

import { useEffect, useRef, useState } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router'
import { Icon } from '../components/Icon'
import { PasswordForm } from '../features/auth/PasswordForm'
import { SearchDialog } from '../features/search/SearchDialog'
import type { Me } from '../lib/types'
import { Brand } from './Brand'
import { PanelContext, type Panel } from './panel'
import { ThemeToggle } from './ThemeToggle'
import { useSignOut } from './useSignOut'

const PORTAL_PAGES = [
  { to: '/', label: 'Overview' },
  { to: '/cases', label: 'Cases' },
  { to: '/freezes', label: 'Freezes' },
  { to: '/documents', label: 'Bank documents' },
  { to: '/notices', label: 'Notices' },
]

const ADMIN_PAGES = [
  { to: '/admin', label: 'Overview' },
  { to: '/admin/banks', label: 'Banks' },
  { to: '/admin/cases', label: 'Cases' },
  { to: '/admin/costs', label: 'LLM cost' },
  { to: '/admin/failures', label: 'Failures' },
]

/** Draws the top bar and the navigation, and puts the open page below them. */
export function AppShell({ me, panel }: { me: Me; panel: Panel }) {
  const [searching, setSearching] = useState(false)
  useSlashKey(() => setSearching(true))
  useScrollToTop()
  const pageLinks = useOpenPageInView()
  const pages = panel.side === 'admin' ? ADMIN_PAGES : PORTAL_PAGES

  return (
    <PanelContext value={panel}>
      <a
        href="#content"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-30 focus:bg-surface focus:px-3 focus:py-2"
      >
        Skip to the page
      </a>
      <header className="sticky top-0 z-20 border-b border-line bg-surface">
        <div className="mx-auto max-w-[90rem] px-4 sm:px-6">
          <div className="flex h-14 items-center gap-3 sm:gap-5">
            <Brand side={panel.side === 'admin' ? 'Admin panel' : (me.bank_name ?? 'Bank portal')} />
            <button
              type="button"
              onClick={() => setSearching(true)}
              className="ml-auto flex h-10 items-center gap-2 rounded-sm border border-line-strong px-2.5 text-muted hover:bg-sunken sm:w-72"
            >
              <Icon name="search" />
              <span className="max-sm:sr-only">Search cases and accounts</span>
              <kbd className="ml-auto rounded-sm border border-line px-1.5 font-mono text-xs max-sm:hidden">/</kbd>
            </button>
            <ThemeToggle />
            <Account me={me} />
          </div>
          <nav ref={pageLinks} aria-label="Pages" className="-mx-1 flex gap-1 overflow-x-auto">
            {pages.map((page) => (
              <NavLink
                key={page.to}
                to={page.to}
                end={page.label === 'Overview'}
                className={({ isActive }) =>
                  `border-b-2 px-2.5 pt-1.5 pb-2 whitespace-nowrap -outline-offset-2 ${
                    isActive ? 'border-blue font-semibold' : 'border-transparent text-muted hover:text-ink'
                  }`
                }
              >
                {page.label}
              </NavLink>
            ))}
          </nav>
        </div>
      </header>
      <main id="content" tabIndex={-1} className="mx-auto max-w-[90rem] px-4 pt-6 pb-20 outline-none sm:px-6">
        <Outlet />
      </main>
      {searching && <SearchDialog onClose={() => setSearching(false)} />}
    </PanelContext>
  )
}

/** Who is signed in, their password, and the way out. */
function Account({ me }: { me: Me }) {
  const signOut = useSignOut()
  const [changing, setChanging] = useState(false)
  return (
    <div className="flex items-center gap-3">
      <p className="hidden max-w-44 truncate text-right text-sm text-muted lg:block" title={me.email}>
        {me.name}
      </p>
      <button
        type="button"
        onClick={() => setChanging(true)}
        className="h-10 text-sm whitespace-nowrap underline decoration-line-strong underline-offset-4 hover:decoration-ink"
      >
        <span className="max-md:hidden">Change password</span>
        <span className="md:hidden">Password</span>
      </button>
      {changing && <PasswordForm me={me} onClose={() => setChanging(false)} />}
      <button
        type="button"
        onClick={() => signOut.mutate()}
        disabled={signOut.isPending}
        className="h-10 text-sm font-medium whitespace-nowrap underline decoration-line-strong underline-offset-4 hover:decoration-ink"
      >
        Sign out
      </button>
    </div>
  )
}

/** "/" opens the search from anywhere, except while somebody is typing. */
function useSlashKey(open: () => void) {
  useEffect(() => {
    /** Opens the search, unless the "/" is part of something being typed. */
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement
      const typing = target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)
      if (event.key !== '/' || typing || event.ctrlKey || event.metaKey || event.altKey) return
      event.preventDefault()
      open()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })
}

/** On a phone the links scroll sideways; this keeps the open page's link in sight. */
function useOpenPageInView() {
  const nav = useRef<HTMLElement>(null)
  const { pathname } = useLocation()
  useEffect(() => {
    const open = nav.current?.querySelector<HTMLElement>('[aria-current=page]')
    if (open) nav.current?.scrollTo({ left: open.offsetLeft - 48 })
  }, [pathname])
  return nav
}

/** A new page starts at its top; filters and links into a page keep their place. */
function useScrollToTop() {
  const { pathname } = useLocation()
  useEffect(() => {
    if (!window.location.hash) window.scrollTo(0, 0)
  }, [pathname])
}

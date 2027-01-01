// The frame of the pages before sign-in: what this product is on one side, the form on the other.

import type { ReactNode } from 'react'
import { Brand } from '../../app/Brand'
import { ThemeToggle } from '../../app/ThemeToggle'
import { usePageTitle } from '../../components/Page'

/** Lays out the two sides; on a phone the form comes first. */
export function AuthFrame({ title, children }: { title: string; children: ReactNode }) {
  usePageTitle(title)
  return (
    <div className="flex min-h-dvh flex-col">
      <header className="mx-auto flex w-full max-w-5xl items-center justify-between px-4 py-4 sm:px-6">
        <Brand />
        <ThemeToggle />
      </header>
      <main className="mx-auto grid w-full max-w-5xl flex-1 content-start gap-x-16 gap-y-10 px-4 py-8 sm:px-6 md:grid-cols-[1fr_24rem] md:py-20">
        <div className="order-2 max-w-[46ch] md:order-none">
          <p className="text-2xl leading-snug font-semibold text-balance md:text-3xl">
            Stolen money is easiest to save in the first hour.
          </p>
          <p className="mt-4 text-muted">
            Golden Hour reads what customers report, follows the money from bank to bank and freezes it under the right
            bank document. Officers see every step, the reason for it and what the system was not sure about.
          </p>
        </div>
        <div className="rounded-md border border-line bg-surface p-5 sm:p-6">
          <h1 className="mb-5 text-xl font-semibold">{title}</h1>
          {children}
        </div>
      </main>
    </div>
  )
}

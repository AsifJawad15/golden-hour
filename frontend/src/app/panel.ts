// Which side of the product is open. The case pages are shared by officers and admins; this
// tells them which API to ask and where their links lead.

import { createContext, useContext } from 'react'
import type { Side } from '../lib/api'

export interface Panel {
  side: Side
  /** Prefix of every link on this side: '' for the bank portal, '/admin' for the admin. */
  base: string
}

export const PORTAL: Panel = { side: 'portal', base: '' }
export const ADMIN: Panel = { side: 'admin', base: '/admin' }

export const PanelContext = createContext<Panel>(PORTAL)

/** The side this component is shown on. */
export const usePanel = (): Panel => useContext(PanelContext)

// A status in words, tinted by what it means. The words carry the meaning on their own.

import type { Label, Tone } from '../lib/labels'
import { Icon, type IconName } from './Icon'

const TINT: Record<Tone, string> = {
  plain: 'bg-sunken text-ink',
  blue: 'bg-blue-soft text-blue',
  red: 'bg-red-soft text-red',
  amber: 'bg-amber-soft text-amber',
  green: 'bg-green-soft text-green',
}

/** Shows a label in the tint of its tone, with an optional icon. */
export function Tag({ label, icon }: { label: Label; icon?: IconName }) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-sm whitespace-nowrap px-1.5 py-0.5 text-[0.8125rem] leading-snug font-medium ${TINT[label.tone]}`}
    >
      {icon && <Icon name={icon} className="size-3.5!" />}
      {label.text}
    </span>
  )
}

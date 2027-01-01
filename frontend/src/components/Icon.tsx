// A small hand-drawn icon set. Icons repeat what the text beside them says, so screen
// readers skip them.

const PATHS = {
  search: 'M7 12A5 5 0 1 0 7 2a5 5 0 0 0 0 10Zm3.6-1.4L14 14',
  sun: 'M8 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM8 1v1.5M8 13.5V15M1 8h1.5M13.5 8H15M3 3l1 1M12 12l1 1M13 3l-1 1M4 12l-1 1',
  moon: 'M13.5 9.5A6 6 0 0 1 6.5 2.5a6 6 0 1 0 7 7Z',
  frozen: 'M8 1.5v13M2.4 4.8l11.2 6.4M13.6 4.8 2.4 11.2M6 2.5l2 1.8 2-1.8M6 13.5l2-1.8 2 1.8',
  cash: 'M1.5 4h13v8h-13zM8 10a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM4 8h.01M12 8h.01',
  moving: 'M2 8h11M9 4l4 4-4 4',
  unsure: 'M5.5 6a2.5 2.5 0 1 1 3.6 2.2C8.3 8.7 8 9 8 10M8 12.8v.1',
  alert: 'M8 2 1.5 13.5h13L8 2ZM8 6.5v3.2M8 11.6v.1',
  check: 'm3 8.5 3.2 3L13 4.5',
  chevron: 'm6 3.5 4.5 4.5L6 12.5',
  plus: 'M8 3v10M3 8h10',
  close: 'm3.5 3.5 9 9M12.5 3.5l-9 9',
  file: 'M4 1.5h5.5L13 5v9.5H4zM9.5 1.5V5H13',
  hidden: 'M2 2l12 12M6.5 6.6a2 2 0 0 0 2.8 2.8M4.2 4.6C2.6 5.6 1.5 8 1.5 8S4 12.5 8 12.5c1.2 0 2.3-.4 3.2-.9M6.7 3.6c.4-.1.9-.1 1.3-.1 4 0 6.5 4.5 6.5 4.5s-.5 1-1.5 2.1',
} as const

export type IconName = keyof typeof PATHS

/** Draws one icon in the colour of the text around it. */
export function Icon({ name, className = '' }: { name: IconName; className?: string }) {
  return (
    <svg
      viewBox="0 0 16 16"
      aria-hidden="true"
      className={`inline-block size-4 shrink-0 fill-none stroke-current ${className}`}
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={PATHS[name]} />
    </svg>
  )
}

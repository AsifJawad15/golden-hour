// "On this page": jumps to a part of a long case. Only on wide screens, where it costs nothing.

import { count as format } from '../../lib/format'

/** The links, with how many items each section holds. */
export function SectionLinks({ sections }: { sections: { id: string; label: string; count?: number }[] }) {
  return (
    <nav aria-label="On this page" className="hidden xl:block">
      <div className="sticky top-32">
        <p className="mb-2 text-sm font-medium">On this page</p>
        <ul className="border-l border-line">
          {sections.map((section) => (
            <li key={section.id}>
              <a
                href={`#${section.id}`}
                className="-ml-px flex justify-between gap-3 border-l border-transparent py-1 pl-3 text-sm text-muted hover:border-ink hover:text-ink"
              >
                {section.label}
                {section.count !== undefined && <span>{format(section.count)}</span>}
              </a>
            </li>
          ))}
        </ul>
      </div>
    </nav>
  )
}

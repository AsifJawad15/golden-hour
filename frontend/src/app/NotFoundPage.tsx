// A wrong address inside the app.

import { Link } from 'react-router'
import { Page } from '../components/Page'
import { usePanel } from './panel'

/** Says that the address is wrong and leads back to the overview. */
export function NotFoundPage() {
  const { base } = usePanel()
  return (
    <Page title="There is no page here" intro="The address may be old or mistyped.">
      <Link to={base || '/'} className="font-medium underline underline-offset-2">
        Go to the overview
      </Link>
    </Page>
  )
}

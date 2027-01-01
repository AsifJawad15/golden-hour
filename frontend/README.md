# Golden Hour front end

The bank portal and the admin panel, one React app. FastAPI serves the build from the same address as the API.

```
npm ci
npm run dev        # http://localhost:5173, /api goes to http://localhost:8001 (change with API_URL)
npm run build      # type-check, then dist/
npm run lint
npm test           # the money map, the headline sentence and the document reader
```

| Looking for | Go to |
|---|---|
| Which page is at which address | `src/app/App.tsx` |
| The case page, top to bottom | `src/features/cases/CasePage.tsx` |
| How the money map is laid out | `src/features/cases/moneyMapLayout.ts` |
| The words for every code from the server | `src/lib/labels.ts` |
| Every request to the server | `src/lib/api.ts`, its shapes in `src/lib/types.ts` |
| How often pages refresh | `src/lib/queries.ts` |
| Colours and fonts | `src/styles.css` |

The server decides who may see what. This app only chooses a fitting screen, shows all text as text, and keeps
nothing in the browser except the choice of light or dark.

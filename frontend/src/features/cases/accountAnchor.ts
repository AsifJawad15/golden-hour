// The address of an account's evidence on the case page, used by the money map's links.

/** Turns an account number, also a shortened one with dots, into a safe id. */
export const accountAnchor = (accountId: string): string => `account-${accountId.replaceAll(/[^\w-]/g, '.')}`

/**
 * An AI assistant's request for access (#209), kept in this tab while the user
 * signs in. That can lead through Entra ID and back, so it has to outlive the page.
 */
const KEY = 'irdoc.assistant-request'
const LIFETIME_MS = 15 * 60 * 1000 // as long as the server accepts it

export const APPROVAL_PATH = '/connect-assistant'

export function storePendingApproval(request: string) {
  try {
    sessionStorage.setItem(KEY, JSON.stringify({ request, at: Date.now() }))
  } catch {
    // No storage: works as long as the user is already signed in
  }
}

export function getPendingApproval(): string | null {
  try {
    const { request, at } = JSON.parse(sessionStorage.getItem(KEY) ?? '{}') as { request?: string; at?: number }
    return request && at && Date.now() - at < LIFETIME_MS ? request : null
  } catch {
    return null
  }
}

export function clearPendingApproval() {
  try {
    sessionStorage.removeItem(KEY)
  } catch {
    // Nothing stored then
  }
}

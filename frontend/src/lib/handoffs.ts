/**
 * Handoff requests remembered by this browser so a staff reply can be shown on a later visit.
 * Holds only the request number and the random conversation id (no question text, no personal data).
 */
export interface SavedHandoff { id: string; sid: string; at: number }

const KEY = 'tm-handoffs'
const MAX = 10
const TTL_MS = 30 * 24 * 3600 * 1000

export function savedHandoffs(): SavedHandoff[] {
  try {
    const list = JSON.parse(localStorage.getItem(KEY) ?? '[]') as SavedHandoff[]
    const now = Date.now()
    return Array.isArray(list)
      ? list.filter((h) => typeof h?.id === 'string' && typeof h?.sid === 'string' && now - h.at < TTL_MS)
      : []
  } catch {
    return []
  }
}

export function saveHandoff(id: string, sid: string): void {
  const list = [{ id, sid, at: Date.now() }, ...savedHandoffs().filter((h) => h.id !== id)].slice(0, MAX)
  localStorage.setItem(KEY, JSON.stringify(list))
}

export function forgetHandoff(id: string): void {
  localStorage.setItem(KEY, JSON.stringify(savedHandoffs().filter((h) => h.id !== id)))
}

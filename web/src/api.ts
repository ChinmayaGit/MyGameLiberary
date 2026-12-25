export const STATUSES = {
  wishlist: 'Wishlist', owned: 'Owned', backlog: 'Backlog', playing: 'Currently playing', completed: 'Completed',
  completed_100: '100% completed', dropped: 'Dropped', on_hold: 'On hold',
}
export const TYPES = {
  purchased: 'Purchased', free: 'Free claim', subscription: 'Subscription', physical: 'Physical copy', borrowed: 'Borrowed',
}
export const STORES = [
  'Steam', 'Epic Games', 'GOG', 'EA App', 'Ubisoft', 'Battle.net', 'STOVE', 'Amazon Luna', 'itch.io', 'Digiphile',
  'Microsoft Store', 'PlayStation', 'Nintendo',
]
export type Status = keyof typeof STATUSES

export type Own = {
  store: string
  edition: string
  platform: string
  purchase_date: string | null
  purchase_price: number | null
  currency: string | null
  ownership_type: keyof typeof TYPES
}
export type Ownership = Own & { id: string; source: string }
export type Meta = {
  metadata_id: string | null
  title: string
  cover_url: string | null
  background_url: string | null
  description: string | null
  release_date: string | null
  website: string | null
  developers: string[]
  publishers: string[]
  genres: string[]
  platforms: string[]
}
export type Game = Meta & {
  id: string
  status: Status
  rating: number | null
  hours_played: number
  favorite: boolean
  notes: string
  added_at: string
  ownerships: Ownership[]
}
export type RowState = 'pending' | 'confirmed' | 'review' | 'duplicate' | 'failed' | 'skipped' | 'added'
export type ImportRow = {
  id: string
  title: string
  state: RowState
  metadata_id: string | null
  candidates: string[]
  note: string
  data: Own
}
export type ImportSummary = { id: string; name: string; created_at: string; counts: Partial<Record<RowState, number>> }
export type Import = {
  id: string
  name: string
  rows: ImportRow[]
  metadata: Record<string, Pick<Meta, 'title' | 'cover_url' | 'release_date'>>
}

export class ApiError extends Error {
  constructor(message: string, public status: number) {
    super(message)
  }
}

export async function api<T = void>(method: string, path: string, body?: object): Promise<T> {
  const form = body instanceof FormData
  const r = await fetch(`/api${path}`, {
    method,
    headers: body && !form ? { 'Content-Type': 'application/json' } : undefined,
    body: form ? body : body && JSON.stringify(body),
  }).catch(() => {
    throw new ApiError('The library server is not running. Start it and try again.', 0)
  })
  if (r.ok) return r.status === 204 ? (undefined as T) : r.json()
  const detail = (await r.json().catch(() => null))?.detail
  const message = Array.isArray(detail)
    ? detail.map((d) => `${d.loc.at(-1).replaceAll('_', ' ')}: ${d.msg}`).join('. ')
    : detail
  throw new ApiError(message || `The server answered with an error (${r.status}).`, r.status)
}

export const year = (d: string | null) => d?.slice(0, 4) ?? ''
export const money = (n: number, currency: string | null) =>
  currency ? new Intl.NumberFormat(undefined, { style: 'currency', currency }).format(n) : n.toFixed(2)

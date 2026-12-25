import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { api, ApiError, money, STATUSES, TYPES, year, type Game, type Meta, type Own, type Ownership, type Status } from './api'
import { Cover } from './Library'

export function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const d = ref.current!
    d.showModal()
    return () => d.close()
  }, [])
  return (
    <dialog ref={ref} aria-label={title} onCancel={(e) => { e.preventDefault(); onClose() }}>
      <div className="dialog-head"><h2>{title}</h2><button onClick={onClose}>Close</button></div>
      {children}
    </dialog>
  )
}

/** Runs an action, keeping its error message and whether it is still running. */
export function useAction() {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const run = async (action: () => Promise<unknown>) => {
    setBusy(true)
    setError('')
    try {
      await action()
    } catch (e) {
      setError((e as Error).message)
    }
    setBusy(false)
  }
  return { error, busy, run, setError }
}

export function OwnershipFields({ own }: { own?: Partial<Own> }) {
  return (
    <div className="fields">
      <label>Store<input name="store" list="stores" maxLength={100} defaultValue={own?.store} /></label>
      <label>Edition<input name="edition" maxLength={100} defaultValue={own?.edition} /></label>
      <label>Platform<input name="platform" maxLength={100} defaultValue={own?.platform} placeholder="PC, PS5…" /></label>
      <label>Ownership
        <select name="ownership_type" defaultValue={own?.ownership_type ?? 'purchased'}>
          {Object.entries(TYPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </label>
      <label>Purchase date<input name="purchase_date" type="date" defaultValue={own?.purchase_date ?? ''} /></label>
      <label>Price<input name="purchase_price" type="number" min="0" step="any" defaultValue={own?.purchase_price ?? ''} /></label>
      <label>Currency
        <input name="currency" pattern="[A-Za-z]{3}" title="Three letters, such as INR" maxLength={3}
          defaultValue={own ? own.currency ?? '' : localStorage.currency ?? 'INR'} />
      </label>
    </div>
  )
}

export function readOwnership(form: HTMLFormElement): Own {
  const f = Object.fromEntries(new FormData(form)) as Record<string, string>
  const currency = f.currency.toUpperCase()
  if (currency) localStorage.currency = currency
  return {
    store: f.store, edition: f.edition, platform: f.platform, ownership_type: f.ownership_type as Own['ownership_type'],
    purchase_date: f.purchase_date || null, purchase_price: f.purchase_price ? Number(f.purchase_price) : null,
    currency: currency || null,
  }
}

/** Searches by name. onPick gets null when the user keeps the typed name without a match. */
export function GameSearch({ initial = '', onPick }: { initial?: string; onPick: (title: string, m: Meta | null) => void }) {
  const [query, setQuery] = useState(initial)
  const [results, setResults] = useState<Meta[]>()
  const { error, busy, run } = useAction()
  const submit = (e: FormEvent) => {
    e.preventDefault()
    setResults(undefined)
    run(async () => setResults(await api('GET', `/search?q=${encodeURIComponent(query)}`)))
  }
  return (
    <>
      <form className="search" onSubmit={submit}>
        <label className="grow">Game name<input autoFocus required maxLength={300} value={query} onChange={(e) => setQuery(e.target.value)} /></label>
        <button className="primary" disabled={busy}>{busy ? 'Searching…' : 'Search'}</button>
      </form>
      {error && <p className="error" role="alert">{error}</p>}
      {results && !results.length && <p>No match found. Console-only games are often missing from the search.</p>}
      <ul className="results">
        {results?.map((m) => (
          <li key={m.metadata_id}>
            <button onClick={() => onPick(m.title, m)}><Cover game={m} /><span>{m.title} <small>{year(m.release_date)}</small></span></button>
          </li>
        ))}
      </ul>
      {query.trim() && (results || error) && <button onClick={() => onPick(query.trim(), null)}>Use “{query.trim()}” without a match</button>}
    </>
  )
}

export function AddGame({ onClose, onChange }: { onClose: () => void; onChange: () => void }) {
  const [picked, setPicked] = useState<{ title: string; meta: Meta | null }>()
  const [status, setStatus] = useState<Status>('owned')
  const [repeat, setRepeat] = useState(false)
  const { error, busy, run } = useAction()
  if (!picked)
    return <Dialog title="Add a game" onClose={onClose}><GameSearch onPick={(title, meta) => setPicked({ title, meta })} /></Dialog>
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const ownership = status === 'wishlist' ? null : readOwnership(e.currentTarget)
    run(async () => {
      try {
        await api('POST', '/games', {
          title: picked.title, metadata_id: picked.meta?.metadata_id ?? null, status, ownership, allow_duplicate: repeat,
        })
      } catch (e) {
        if (e instanceof ApiError && e.status === 409 && ownership) setRepeat(true)
        throw e
      }
      onChange()
      onClose()
    })
  }
  return (
    <Dialog title={picked.title} onClose={onClose}>
      <form onSubmit={submit}>
        <label>Status
          <select value={status} onChange={(e) => setStatus(e.target.value as Status)}>
            {Object.entries(STATUSES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        {status !== 'wishlist' && <OwnershipFields />}
        {error && <p className="error" role="alert">{error}</p>}
        <p className="actions">
          <button className="primary" disabled={busy}>{repeat ? 'Add another copy' : 'Add to library'}</button>
          <button type="button" onClick={() => { setPicked(undefined); setRepeat(false) }}>Back to search</button>
        </p>
      </form>
    </Dialog>
  )
}

export function GameDetails({ game, onClose, onChange }: { game: Game; onClose: () => void; onChange: () => Promise<void> }) {
  const [editing, setEditing] = useState<string>()
  const { error, busy, run } = useAction()
  const act = (method: string, path: string, body?: object, after?: () => void) =>
    run(async () => {
      await api(method, path, body)
      await onChange()
      after?.()
    })
  const save = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const f = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>
    act('PATCH', `/games/${game.id}`, {
      title: f.title, cover_url: f.cover_url, status: f.status, rating: f.rating ? Number(f.rating) : null,
      hours_played: Number(f.hours_played), favorite: f.favorite === 'on', notes: f.notes,
    }, onClose)
  }
  const ownForm = (own?: Ownership) => (
    <form className="panel" onSubmit={(e) => {
      e.preventDefault()
      act(own ? 'PUT' : 'POST', own ? `/ownerships/${own.id}` : `/games/${game.id}/ownerships`,
        readOwnership(e.currentTarget), () => setEditing(undefined))
    }}>
      <OwnershipFields own={own} />
      <p className="actions">
        <button className="primary" disabled={busy}>Save copy</button>
        <button type="button" onClick={() => setEditing(undefined)}>Cancel</button>
      </p>
    </form>
  )
  const facts = [
    ['Released', game.release_date], ['Developer', game.developers.join(', ')], ['Publisher', game.publishers.join(', ')],
    ['Genres', game.genres.join(', ')], ['Platforms', game.platforms.join(', ')],
  ].filter(([, v]) => v)

  return (
    <Dialog title={game.title} onClose={onClose}>
      {game.background_url && <img className="hero" src={game.background_url} alt="" />}
      {game.description && <p>{game.description}</p>}
      <dl className="facts">{facts.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
      {game.website && <p><a href={game.website} target="_blank" rel="noreferrer">Open store page</a></p>}
      {error && <p className="error" role="alert">{error}</p>}

      <h3>Copies you own</h3>
      {!game.ownerships.length && <p>None yet.</p>}
      <ul className="copies">
        {game.ownerships.map((o) => (
          <li key={o.id}>
            {editing === o.id ? ownForm(o) : (
              <>
                <span>
                  <strong>{[o.store || 'Unknown store', o.edition, o.platform].filter(Boolean).join(' · ')}</strong>
                  <small>
                    {[TYPES[o.ownership_type], o.purchase_date, o.purchase_price != null && money(o.purchase_price, o.currency),
                      o.source === 'manual' ? 'added by hand' : `from ${o.source}`].filter(Boolean).join(' · ')}
                  </small>
                </span>
                <button onClick={() => setEditing(o.id)}>Edit</button>
                <button disabled={busy} onClick={() => confirm('Remove this copy?') && act('DELETE', `/ownerships/${o.id}`)}>Remove</button>
              </>
            )}
          </li>
        ))}
      </ul>
      {editing === 'new' ? ownForm() : <button onClick={() => setEditing('new')}>Add a copy</button>}

      <h3>Your notes</h3>
      <form onSubmit={save}>
        <div className="fields">
          <label>Status
            <select name="status" defaultValue={game.status} key={game.status}>
              {Object.entries(STATUSES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </label>
          <label>Rating, 1 to 10<input name="rating" type="number" min="1" max="10" defaultValue={game.rating ?? ''} /></label>
          <label>Hours played<input name="hours_played" type="number" min="0" step="any" required defaultValue={game.hours_played} /></label>
          <label className="check"><input name="favorite" type="checkbox" defaultChecked={game.favorite} /> Favorite</label>
          <label className="wide">Title<input name="title" required maxLength={300} defaultValue={game.title} /></label>
          <label className="wide">Cover image address<input name="cover_url" type="url" pattern="https://.*" title="An address that starts with https://" defaultValue={game.cover_url ?? ''} /></label>
          <label className="wide">Notes<textarea name="notes" rows={3} defaultValue={game.notes} /></label>
        </div>
        <p className="actions">
          <button className="primary" disabled={busy}>Save</button>
          <button type="button" className="danger" disabled={busy}
            onClick={() => confirm(`Delete ${game.title} and its copies from your library?`) && act('DELETE', `/games/${game.id}`)}>
            Delete game
          </button>
        </p>
      </form>
    </Dialog>
  )
}

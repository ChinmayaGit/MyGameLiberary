import { useMemo, useState } from 'react'
import { money, STATUSES, year, type Game, type Status } from './api'

const SORTS: Record<string, (a: Game, b: Game) => number> = {
  'Recently added': (a, b) => b.added_at.localeCompare(a.added_at),
  Name: (a, b) => a.title.localeCompare(b.title, undefined, { numeric: true }),
  'Release date': (a, b) => (b.release_date ?? '').localeCompare(a.release_date ?? ''),
  'Purchase date': (a, b) => lastBought(b).localeCompare(lastBought(a)),
}
const lastBought = (g: Game) => g.ownerships.reduce((d, o) => (o.purchase_date && o.purchase_date > d ? o.purchase_date : d), '')
const plain = (s: string) => s.normalize('NFKD').replace(/[\p{M}™®'’]/gu, '').toLowerCase()

export function Cover({ game }: { game: { title: string; cover_url: string | null } }) {
  const [broken, setBroken] = useState<string>()
  return game.cover_url && broken !== game.cover_url ? (
    <img className="cover" src={game.cover_url} alt="" loading="lazy" onError={() => setBroken(game.cover_url!)} />
  ) : (
    <span className="cover blank" aria-hidden="true">{game.title}</span>
  )
}

function Pick({ label, value, options, onChange }: {
  label: string; value: string; options: [string, string][]; onChange: (v: string) => void
}) {
  return (
    <label>
      {label}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {options.map(([v, text]) => <option key={v} value={v}>{text}</option>)}
      </select>
    </label>
  )
}

export function Library({ games, onOpen, onAdd }: { games: Game[]; onOpen: (id: string) => void; onAdd: () => void }) {
  const [query, setQuery] = useState('')
  const [store, setStore] = useState('')
  const [genre, setGenre] = useState('')
  const [status, setStatus] = useState('')
  const [sort, setSort] = useState('Recently added')

  const stats = useMemo(() => {
    const owned = games.filter((g) => g.ownerships.length)
    const spent: Record<string, number> = {}
    for (const o of games.flatMap((g) => g.ownerships))
      if (o.purchase_price) spent[o.currency ?? ''] = (spent[o.currency ?? ''] ?? 0) + o.purchase_price
    const done = owned.filter((g) => g.status.startsWith('completed')).length
    return [
      ['Games owned', String(owned.length)],
      ['Playing now', String(games.filter((g) => g.status === 'playing').length)],
      ['Completed', owned.length ? `${Math.round((done / owned.length) * 100)}%` : '0%'],
      ['Spent', Object.entries(spent).map(([c, n]) => money(n, c || null)).join(' + ') || '0'],
    ]
  }, [games])

  const count = (values: string[]) => {
    const n = new Map<string, number>()
    for (const v of values) if (v) n.set(v, (n.get(v) ?? 0) + 1)
    return [...n].sort(([a], [b]) => a.localeCompare(b)).map(([v, c]): [string, string] => [v, `${v} (${c})`])
  }
  const stores = useMemo(() => count(games.flatMap((g) => [...new Set(g.ownerships.map((o) => o.store))])), [games])
  const genres = useMemo(() => count(games.flatMap((g) => g.genres)), [games])

  const shown = useMemo(() => games.filter((g) =>
    plain(g.title).includes(plain(query.trim())) &&
    (!store || g.ownerships.some((o) => o.store === store)) &&
    (!genre || g.genres.includes(genre)) &&
    (!status || g.status === status)).sort(SORTS[sort]), [games, query, store, genre, status, sort])

  if (!games.length)
    return (
      <section className="empty">
        <h2>Your shelf is empty</h2>
        <p>Bring in every game you own at once from a list, a spreadsheet or a screenshot, or add them one at a time.</p>
        <a className="button primary" href="#import">Import games</a> <button onClick={onAdd}>Add one game</button>
      </section>
    )

  return (
    <>
      <dl className="stats">{stats.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
      <div className="filters">
        <label className="grow">Search<input type="search" value={query} onChange={(e) => setQuery(e.target.value)} /></label>
        <Pick label="Store" value={store} onChange={setStore} options={[['', 'All stores'], ...stores]} />
        <Pick label="Genre" value={genre} onChange={setGenre} options={[['', 'All genres'], ...genres]} />
        <Pick label="Status" value={status} onChange={setStatus} options={[['', 'Any status'], ...Object.entries(STATUSES)]} />
        <Pick label="Sort by" value={sort} onChange={setSort} options={Object.keys(SORTS).map((s) => [s, s])} />
      </div>
      <p className="bar" role="status">
        <span>{shown.length === games.length ? `${games.length} ${games.length === 1 ? 'game' : 'games'}` : `${shown.length} of ${games.length} games`}</span>
        <span>Export library: <a href="/api/export.json">JSON</a> <a href="/api/export.csv">CSV</a></span>
      </p>
      {!shown.length && <p>No games match these filters.</p>}
      <ul className="grid">
        {shown.map((g) => (
          <li key={g.id}>
            <button className="tile" onClick={() => onOpen(g.id)}>
              <Cover game={g} />
              <strong>{g.favorite && <span aria-label="Favorite">★ </span>}{g.title}</strong>
              <small>{[year(g.release_date), ...new Set(g.ownerships.map((o) => o.store))].filter(Boolean).join(' · ')}</small>
              {g.status !== 'owned' && <small className="tag">{STATUSES[g.status as Status]}</small>}
            </button>
          </li>
        ))}
      </ul>
    </>
  )
}

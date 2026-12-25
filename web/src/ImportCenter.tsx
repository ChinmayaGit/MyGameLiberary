import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { api, TYPES, year, type Import, type ImportRow, type ImportSummary, type RowState } from './api'
import { Dialog, GameSearch, OwnershipFields, readOwnership, useAction } from './GameDialogs'
import { Cover } from './Library'

const STATES: Record<RowState, string> = {
  review: 'Needs review', confirmed: 'Ready to add', duplicate: 'Already owned', failed: 'Lookup failed',
  pending: 'Matching', skipped: 'Skipped', added: 'Added',
}
const ORDER = Object.keys(STATES) as RowState[]

export function ImportCenter({ id, onAdded }: { id?: string; onAdded: () => void }) {
  return id ? <Review key={id} id={id} onAdded={onAdded} /> : <Start />
}

function Start() {
  const [history, setHistory] = useState<ImportSummary[]>([])
  const { error, busy, run } = useAction()
  const load = () => api<ImportSummary[]>('GET', '/imports').then(setHistory)
  useEffect(() => { run(load) }, [])
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = new FormData(e.currentTarget)
    // An empty file input still submits one nameless file.
    if (!(form.get('files') as File)?.name) form.delete('files')
    run(async () => {
      const { id } = await api<{ id: string }>('POST', '/imports', form)
      location.hash = `#import/${id}`
    })
  }
  return (
    <>
      <h2>Import games</h2>
      <p>Nothing joins your library until you have checked the matches.</p>
      <form className="import-form" onSubmit={submit}>
        <label>Paste game names, one per line<textarea name="text" rows={9} /></label>
        <label>Or choose files
          <input name="files" type="file" multiple accept=".csv,.tsv,.xlsx,.xlsm,.json,.txt,.png,.jpg,.jpeg,.webp,.bmp" />
          <small>CSV, Excel, JSON, TXT, or screenshots. Spreadsheets need a column named Title, Game or Name.</small>
        </label>
        <div className="fields">
          <label>Store, if the list does not say<input name="store" list="stores" maxLength={100} /></label>
          <label>Ownership
            <select name="ownership_type">{Object.entries(TYPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
          </label>
        </div>
        {error && <p className="error" role="alert">{error}</p>}
        <button className="primary" disabled={busy}>{busy ? 'Reading…' : 'Find matches'}</button>
      </form>
      {history.length > 0 && <h3>Import history</h3>}
      <ul className="copies">
        {history.map((i) => (
          <li key={i.id}>
            <span>
              <a href={`#import/${i.id}`}>{i.name}</a>
              <small>
                {new Date(i.created_at).toLocaleString()} · {ORDER.filter((s) => i.counts[s]).map((s) => `${i.counts[s]} ${STATES[s].toLowerCase()}`).join(', ')}
              </small>
            </span>
            <button disabled={busy} onClick={() => confirm('Delete this import from the history? Games already added stay in your library.') &&
              run(async () => { await api('DELETE', `/imports/${i.id}`); await load() })}>Delete</button>
          </li>
        ))}
      </ul>
    </>
  )
}

function Review({ id, onAdded }: { id: string; onAdded: () => void }) {
  const [data, setData] = useState<Import>()
  const [tab, setTab] = useState<RowState>()
  const [added, setAdded] = useState(0)
  const [searching, setSearching] = useState<ImportRow>()
  const { error, busy, run } = useAction()
  const load = useCallback(() => api<Import>('GET', `/imports/${id}`).then(setData), [id])
  useEffect(() => { run(load) }, [load])

  const count = (s: RowState) => data?.rows.filter((r) => r.state === s).length ?? 0
  const pending = count('pending')
  useEffect(() => {
    if (!pending) return
    const t = setTimeout(() => load().catch(() => setData((d) => d && { ...d })), 1000)
    return () => clearTimeout(t)
  }, [data, pending, load])

  if (!data) return error ? <p className="error" role="alert">{error} <a href="#import">Back to import</a></p> : <p>Loading…</p>
  const patch = (row: ImportRow, body: object) =>
    run(async () => { await api('PATCH', `/import-rows/${row.id}`, body); await load() })
  const tabs = ORDER.filter(count)
  const current = tab && count(tab) ? tab : tabs[0]
  const ready = count('confirmed')

  return (
    <>
      <p><a href="#import">Back to import</a></p>
      <h2>{data.name}</h2>
      {pending > 0 && (
        <p role="status">
          <progress max={data.rows.length} value={data.rows.length - pending} /> Matching {data.rows.length - pending} of {data.rows.length}
        </p>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      {added > 0 && <p role="status">Added {added} {added === 1 ? 'game' : 'games'}. <a href="#">See your library</a></p>}
      <div className="bar sticky">
        <div className="tabs" role="group" aria-label="Show">
          {tabs.map((s) => <button key={s} aria-pressed={s === current} onClick={() => setTab(s)}>{STATES[s]} {count(s)}</button>)}
        </div>
        {count('failed') > 0 && <button disabled={busy} onClick={() => run(async () => { await api('POST', `/imports/${id}/retry`); await load() })}>Retry failed</button>}
        <button className="primary" disabled={busy || pending > 0 || !ready} onClick={() => run(async () => {
          setAdded((await api<{ added: number }>('POST', `/imports/${id}/commit`)).added)
          await load()
          onAdded()
        })}>Add {ready} to library</button>
      </div>
      <ul className="rows">
        {data.rows.filter((r) => r.state === current).map((r) => (
          <Row key={r.id} row={r} metadata={data.metadata} busy={busy} patch={(b) => patch(r, b)} onSearch={() => setSearching(r)} />
        ))}
      </ul>
      {searching && (
        <Dialog title={`Match “${searching.title}”`} onClose={() => setSearching(undefined)}>
          <GameSearch initial={searching.title} onPick={(title, meta) => {
            patch(searching, { metadata_id: meta?.metadata_id ?? null, state: 'confirmed', ...(meta ? {} : { title }) })
            setSearching(undefined)
          }} />
        </Dialog>
      )}
    </>
  )
}

function Row({ row, metadata, busy, patch, onSearch }: {
  row: ImportRow; metadata: Import['metadata']; busy: boolean; patch: (b: object) => void; onSearch: () => void
}) {
  const [editing, setEditing] = useState(false)
  const match = row.metadata_id ? metadata[row.metadata_id] : undefined
  const open = row.state !== 'added' && row.state !== 'pending'
  const d = row.data
  const copy = [d.store, d.edition, d.platform, d.purchase_date, d.purchase_price != null && `${d.purchase_price} ${d.currency ?? ''}`]
  return (
    <li>
      <Cover game={match ?? { title: '', cover_url: null }} />
      <div className="detected">
        <strong>{row.title}</strong>
        <small>{copy.filter(Boolean).join(' · ') || 'No store set'}</small>
        {row.note && <small className="warn">{row.note}</small>}
      </div>
      {open ? (
        <label className="match">Match
          <select value={row.metadata_id ?? ''} disabled={busy}
            onChange={(e) => patch({ metadata_id: e.target.value || null, state: 'confirmed' })}>
            <option value="">No match, keep the name as typed</option>
            {[...new Set([...row.candidates, ...(row.metadata_id ? [row.metadata_id] : [])])].map((c) => (
              <option key={c} value={c}>{metadata[c]?.title ?? row.title} {year(metadata[c]?.release_date ?? null)}</option>
            ))}
          </select>
        </label>
      ) : <span className="match">{match?.title}</span>}
      {open && (
        <div className="actions">
          {row.state === 'duplicate' && <button disabled={busy} onClick={() => patch({ keep_duplicate: true })}>Add anyway</button>}
          {(row.state === 'review' || row.state === 'failed' || row.state === 'skipped') && (
            <button className="primary" disabled={busy} onClick={() => patch({ state: 'confirmed' })}>{row.metadata_id ? 'Confirm' : 'Keep as typed'}</button>
          )}
          <button disabled={busy} onClick={onSearch}>Search</button>
          <button aria-expanded={editing} onClick={() => setEditing(!editing)}>Edit copy</button>
          {row.state !== 'skipped' && <button disabled={busy} onClick={() => patch({ state: 'skipped' })}>Skip</button>}
        </div>
      )}
      {editing && (
        <form className="panel" onSubmit={(e) => { e.preventDefault(); patch({ ownership: readOwnership(e.currentTarget) }); setEditing(false) }}>
          <OwnershipFields own={d} />
          <button className="primary" disabled={busy}>Save copy</button>
        </form>
      )}
    </li>
  )
}

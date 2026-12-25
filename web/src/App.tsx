import { useCallback, useEffect, useState } from 'react'
import { AddGame, GameDetails } from './GameDialogs'
import { ImportCenter } from './ImportCenter'
import { Library } from './Library'
import { api, STORES, type Game } from './api'

export function App() {
  const [hash, setHash] = useState(location.hash)
  const [games, setGames] = useState<Game[]>()
  const [error, setError] = useState('')
  const [adding, setAdding] = useState(false)
  const [openId, setOpenId] = useState<string>()

  const reload = useCallback(
    () => api<Game[]>('GET', '/games').then((g) => (setGames(g), setError('')), (e) => setError(e.message)),
    [],
  )
  useEffect(() => {
    reload()
    const onHash = () => setHash(location.hash)
    addEventListener('hashchange', onHash)
    return () => removeEventListener('hashchange', onHash)
  }, [reload])

  const importing = hash.startsWith('#import')
  const open = games?.find((g) => g.id === openId)
  const stores = [...new Set([...STORES, ...(games ?? []).flatMap((g) => g.ownerships.map((o) => o.store))])].filter(Boolean)

  return (
    <>
      <header>
        <h1>Game Library</h1>
        <nav>
          <a href="#" aria-current={importing ? undefined : 'page'}>All games</a>
          <a href="#import" aria-current={importing ? 'page' : undefined}>Import</a>
        </nav>
        <button className="primary" onClick={() => setAdding(true)}>Add game</button>
      </header>
      <main>
        {error && <p className="error" role="alert">{error} <button onClick={reload}>Try again</button></p>}
        {importing ? (
          <ImportCenter id={hash.split('/')[1]} onAdded={reload} />
        ) : (
          games && <Library games={games} onOpen={setOpenId} onAdd={() => setAdding(true)} />
        )}
      </main>
      <datalist id="stores">{stores.map((s) => <option key={s} value={s} />)}</datalist>
      {adding && <AddGame onClose={() => setAdding(false)} onChange={reload} />}
      {open && <GameDetails key={open.id} game={open} onClose={() => setOpenId(undefined)} onChange={reload} />}
    </>
  )
}

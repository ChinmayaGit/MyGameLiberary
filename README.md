# Game Library

One place for every game you own, whichever store it came from. It runs on your computer and needs no gaming accounts.

## Run it

Needs [uv](https://docs.astral.sh/uv/) and Node.js.

```sh
(cd web && npm install && npm run build)
uv run uvicorn server.app:app
```

Then open http://localhost:8000.

## Import

Paste names, or upload CSV, Excel, JSON, TXT or screenshots. Only an exact name match is marked ready; everything else
waits for your review, and nothing joins the library until you press **Add to library**.

Spreadsheets need a column named Title, Game or Name. These columns are also read when present: store, edition,
platform, purchase date, price, currency, ownership type, status, rating, hours played, favorite, notes.

## Your data

Everything is in `data/library.db`. Uploaded files are read and discarded; only their names are kept.
The JSON export is a full backup: import it to restore the library, even offline. CSV is meant for spreadsheets.

Game names are sent to Steam's public store search to find metadata and artwork. Nothing else leaves your computer.

## Develop

```sh
uv run uvicorn server.app:app --reload   # API
cd web && npm run dev                    # interface, on its own port
uv run pytest                            # tests
```

- `server/parse.py` reads files, `server/library.py` matches names and finds duplicates, `server/app.py` is the API.
- `server/steam.py` is the metadata provider. To use IGDB or RAWG, write a module with the same `search` and `details`.
# MyGameLiberary

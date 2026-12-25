"""Matching names to games, spotting duplicates, adding to the library."""
import json
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from threading import Lock, Thread
from uuid import uuid4

from . import steam as provider
from .db import db, insert, update
from .parse import GAME_FIELDS, LIST_FIELDS

EDITION = re.compile(
    r"[\s:,–—-]*\(?\b((?:(?:digital|super|game of the year|goty|deluxe|ultimate|complete|definitive|gold|premium|"
    r"standard|collector'?s|legendary|enhanced|special|anniversary)\s+)+edition|goty)\b\)?\s*$", re.I)


def norm(title):
    s = re.sub("[™®©'’]", "", title).replace("&", " and ")
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).casefold()
    return " ".join("".join(c if c.isalnum() else " " for c in s).split()) or title.strip().casefold()


def split_edition(title):
    """('Cyberpunk 2077 Ultimate Edition') -> ('Cyberpunk 2077', 'Ultimate Edition')"""
    m = EDITION.search(title)
    return (title[:m.start()].strip(), m[1]) if m and m.start() else (title, "")


def _remember(metas):
    with db(write=True) as c:
        c.executemany("INSERT OR REPLACE INTO metadata VALUES (?,?)", [(k, json.dumps(v)) for k, v in metas.items()])


def _search(title):
    """Results for the full name, and for the name without edition and year when it has them."""
    base = re.sub(r"\s*\((19|20)\d\d\)\s*$", "", split_edition(title)[0])
    return provider.search(title), (provider.search(base) if base != title else [])


def search(title):
    full, base = _search(title)
    metas = {m["metadata_id"]: m for m in full + base}
    _remember(metas)
    return list(metas.values())


def _classify(title, full, base):
    """(state, candidates best first). Only a single exact name match is confirmed."""
    exact = [m for m in full if norm(m["title"]) == norm(title)]
    # The plain game comes before other products when the name only adds an edition.
    ordered = list(dict.fromkeys(m["metadata_id"] for m in exact + base + full))[:8]
    return ("confirmed" if len(exact) == 1 else "review"), ordered


_running, _running_lock = set(), Lock()


def start_matching(import_id):
    with _running_lock:
        if import_id in _running:
            return
        _running.add(import_id)
    Thread(target=_match, args=(import_id,), daemon=True).start()


def _match(import_id):
    try:
        while True:
            with db() as c:
                rows = c.execute("SELECT id, title, data FROM import_rows WHERE import_id=? AND state='pending' "
                                 "ORDER BY pos LIMIT 40", (import_id,)).fetchall()
            if not rows:
                break
            _match_batch(rows)
        with db(write=True) as c:
            mark_duplicates(c, import_id)
    finally:
        with _running_lock:
            _running.discard(import_id)


def _match_batch(rows):
    def look_up(row):
        known = json.loads(row["data"])["metadata_id"]
        try:
            if known and re.fullmatch(r"steam:\d{1,10}", known):
                game = provider.details([known])
                if game:
                    return game, []
            return _search(row["title"])
        except (OSError, ValueError, KeyError):
            return None

    with ThreadPoolExecutor(8) as pool:
        found = list(pool.map(look_up, rows))
    metas = {m["metadata_id"]: m for f in found if f for ms in f for m in ms}
    _remember(metas)
    with db(write=True) as c:
        for row, f in zip(rows, found):
            data = json.loads(row["data"])
            # The user may have edited or skipped this row while the lookup ran.
            if c.execute("SELECT state FROM import_rows WHERE id=?", (row["id"],)).fetchone()["state"] != "pending":
                continue
            if f is None:
                update(c, "import_rows", row["id"], {"state": "failed"})
                continue
            state, ids = _classify(row["title"], *f)
            best = ids[0] if ids else None
            if best and best == data["metadata_id"]:
                state = "confirmed"
            if data.get("ocr"):
                # Screens are full of short words that are also game names, and of text that is no game at all.
                if not ids:
                    state = "skipped"
                elif len(norm(row["title"])) < 5:
                    state = "review"
            if best and not data["edition"] and norm(metas[best]["title"]) != norm(row["title"]):
                data["edition"] = split_edition(row["title"])[1]
            update(c, "import_rows", row["id"], {"state": state, "metadata_id": best, "candidates": ids, "data": data})


def find_game(c, metadata_id, title):
    if metadata_id:
        found = c.execute("SELECT id FROM games WHERE metadata_id=?", (metadata_id,)).fetchone()
        if found:
            return found["id"]
    # A game typed in by hand is the same game once it is matched; two different matches never are.
    where = "WHERE metadata_id IS NULL" if metadata_id else ""
    return next((g["id"] for g in c.execute(f"SELECT id, title FROM games {where}") if norm(g["title"]) == norm(title)), None)


def _own_key(own):
    return tuple(norm(own[k]) if own[k] else "" for k in ("store", "edition", "platform"))


def _is_duplicate(own, existing):
    """The same copy again, or a bare name for a game that is already there."""
    return bool(existing) and (_own_key(own) in existing or not own["store"])


def is_owned(c, game_id, own):
    return _is_duplicate(own, {_own_key(o) for o in c.execute("SELECT * FROM ownerships WHERE game_id=?", (game_id,))})


def mark_duplicates(c, import_id):
    """Recomputes which accepted rows repeat the library or an earlier row."""
    by_meta, by_title, copies = {}, {}, {}
    for g in c.execute("SELECT id, title, metadata_id FROM games"):
        if g["metadata_id"]:
            by_meta[g["metadata_id"]] = g["id"]
        by_title.setdefault((norm(g["title"]), bool(g["metadata_id"])), g["id"])
        copies[g["id"]] = set()
    for o in c.execute("SELECT * FROM ownerships"):
        copies[o["game_id"]].add(_own_key(o))
    rows = c.execute(
        "SELECT r.*, json_extract(m.json,'$.title') AS meta_title FROM import_rows r LEFT JOIN metadata m "
        "ON m.id=r.metadata_id WHERE import_id=? AND state IN ('confirmed','duplicate') ORDER BY pos", (import_id,)).fetchall()
    for r in rows:
        own, name = json.loads(r["data"]), norm(r["meta_title"] or r["title"])
        game = by_meta.get(r["metadata_id"]) or by_title.get((name, False))
        if not game and not r["metadata_id"]:
            game = by_title.get((name, True))
        known = game is not None
        if not known:
            game = r["id"]
            by_title.setdefault((name, bool(r["metadata_id"])), game)
        if r["metadata_id"]:
            by_meta.setdefault(r["metadata_id"], game)
        existing = copies.setdefault(game, set())
        # A wishlist row repeats any game that is already there.
        repeat = _is_duplicate(own, existing) if own["owned"] else known
        state = "duplicate" if repeat and not r["keep_duplicate"] else "confirmed"
        if state != r["state"]:
            update(c, "import_rows", r["id"], {"state": state})
        if state == "confirmed" and own["owned"]:
            existing.add(_own_key(own))


def add(c, title, metadata_id, own, personal, source, game=None):
    """Adds an ownership (own may be None), creating the game when it is new. Returns the game id."""
    meta = game
    if not meta and metadata_id:
        cached = c.execute("SELECT json FROM metadata WHERE id=?", (metadata_id,)).fetchone()
        meta = json.loads(cached["json"]) if cached else None
        if not meta:
            metadata_id = None
    fields = {k: meta[k] for k in GAME_FIELDS if k in meta} if meta else {"title": title}
    game_id = find_game(c, metadata_id, fields["title"])
    if not game_id:
        game_id = str(uuid4())
        insert(c, "games", {"id": game_id, **fields, **personal})
    else:
        row = c.execute("SELECT metadata_id, status FROM games WHERE id=?", (game_id,)).fetchone()
        if metadata_id and not row["metadata_id"]:
            update(c, "games", game_id, fields)
        if own and row["status"] == "wishlist":
            update(c, "games", game_id, {"status": "owned"})
    if own:
        keep = ("store", "edition", "platform", "purchase_date", "purchase_price", "currency")
        insert(c, "ownerships", {"id": str(uuid4()), "game_id": game_id, **{k: own[k] for k in keep},
                                 "ownership_type": own["ownership_type"] or "purchased", "source": source})
    return game_id


def commit(c, import_id):
    mark_duplicates(c, import_id)
    rows = c.execute("SELECT * FROM import_rows WHERE import_id=? AND state='confirmed' ORDER BY pos", (import_id,)).fetchall()
    for r in rows:
        d = json.loads(r["data"])
        personal = {"status": d["status"] or "owned", "rating": d["rating"], "hours_played": d["hours_played"],
                    "favorite": int(d["favorite"]), "notes": d["notes"]}
        add(c, r["title"], r["metadata_id"], d if d["owned"] else None, personal, d["source"], d.get("game"))
        update(c, "import_rows", r["id"], {"state": "added"})
    return len(rows)


def as_dict(row):
    d = dict(row)
    for k in LIST_FIELDS:
        d[k] = json.loads(d[k])
    d["favorite"] = bool(d["favorite"])
    return d


def all_games(c):
    games = {g["id"]: as_dict(g) | {"ownerships": []} for g in c.execute("SELECT * FROM games ORDER BY added_at DESC")}
    for o in c.execute("SELECT * FROM ownerships ORDER BY purchase_date"):
        games[o["game_id"]]["ownerships"].append(dict(o))
    return list(games.values())

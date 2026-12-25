import csv
import io
import json
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import library
from .db import db, init, insert, update
from .parse import GAME_FIELDS, OWNERSHIP_TYPES, STATUSES, ParseError, from_text, parse_file

MAX_UPLOAD = 25 * 1024 * 1024
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
Status = Literal[STATUSES]
OwnershipType = Literal[OWNERSHIP_TYPES]


class Ownership(BaseModel):
    store: Short = ""
    edition: Short = ""
    platform: Short = ""
    purchase_date: date | None = None
    purchase_price: float | None = Field(None, ge=0, allow_inf_nan=False)
    currency: Annotated[str, StringConstraints(pattern="^[A-Z]{3}$")] | None = None
    ownership_type: OwnershipType = "purchased"


class NewGame(BaseModel):
    title: Title
    metadata_id: str | None = None
    status: Status = "owned"
    ownership: Ownership | None = None
    allow_duplicate: bool = False


class GamePatch(BaseModel):
    title: Title = None
    cover_url: Annotated[str, StringConstraints(pattern="^https://|^$")] = None
    status: Status = None
    rating: int | None = Field(None, ge=1, le=10)
    hours_played: float = Field(None, ge=0, allow_inf_nan=False)
    favorite: bool = None
    notes: str = None


class RowPatch(BaseModel):
    title: Title = None
    metadata_id: str | None = None
    state: Literal["confirmed", "skipped", "review"] = None
    keep_duplicate: bool = None
    ownership: Ownership = None


@asynccontextmanager
async def lifespan(_):
    init()
    with db() as c:
        unfinished = c.execute("SELECT DISTINCT import_id FROM import_rows WHERE state='pending'").fetchall()
    for r in unfinished:
        library.start_matching(r["import_id"])
    yield


app = FastAPI(title="Game Library", lifespan=lifespan)
# There is no login, so only this computer may talk to the server, and no website may pose as it.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])


def found(ok):
    if not ok:
        raise HTTPException(404, "Not found. It may have been deleted.")


@app.get("/api/games")
def games():
    with db() as c:
        return library.all_games(c)


@app.get("/api/search")
def search(q: str):
    try:
        return library.search(q) if q.strip() else []
    except (OSError, ValueError, KeyError):
        raise HTTPException(502, "Game search is unavailable. Check your connection, or add the game without a match.")


@app.post("/api/games", status_code=201)
def add_game(body: NewGame):
    own = body.ownership and body.ownership.model_dump(mode="json")
    with db(write=True) as c:
        title = body.title
        meta = c.execute("SELECT json FROM metadata WHERE id=?", (body.metadata_id,)).fetchone()
        if meta:
            title = json.loads(meta["json"])["title"]
        existing = library.find_game(c, body.metadata_id if meta else None, title)
        if existing and not body.allow_duplicate and (not own or library.is_owned(c, existing, own)):
            raise HTTPException(409, f"{title} is already in your library.")
        return {"id": library.add(c, body.title, body.metadata_id, own, {"status": body.status}, "manual")}


@app.patch("/api/games/{id}", status_code=204)
def edit_game(id: str, body: GamePatch):
    with db(write=True) as c:
        found(update(c, "games", id, body.model_dump(exclude_unset=True)))


@app.delete("/api/games/{id}", status_code=204)
def delete_game(id: str):
    with db(write=True) as c:
        found(c.execute("DELETE FROM games WHERE id=?", (id,)).rowcount)


@app.post("/api/games/{id}/ownerships", status_code=201)
def add_ownership(id: str, body: Ownership):
    with db(write=True) as c:
        found(c.execute("SELECT 1 FROM games WHERE id=?", (id,)).fetchone())
        insert(c, "ownerships", {"id": str(uuid4()), "game_id": id, **body.model_dump(mode="json"), "source": "manual"})
        c.execute("UPDATE games SET status='owned' WHERE id=? AND status='wishlist'", (id,))


@app.put("/api/ownerships/{id}", status_code=204)
def edit_ownership(id: str, body: Ownership):
    with db(write=True) as c:
        found(update(c, "ownerships", id, body.model_dump(mode="json")))


@app.delete("/api/ownerships/{id}", status_code=204)
def delete_ownership(id: str):
    with db(write=True) as c:
        found(c.execute("DELETE FROM ownerships WHERE id=?", (id,)).rowcount)


@app.post("/api/imports", status_code=201)
def create_import(files: list[UploadFile] = File([]), text: str = Form(""), store: str = Form("", max_length=100),
                  ownership_type: OwnershipType = Form("purchased")):
    rows, names = [], []
    if text.strip():
        names.append("Pasted list")
        rows += [(r, "Pasted list") for r in from_text(text)]
    for f in files:
        name = f.filename or "file"
        if (f.size or 0) > MAX_UPLOAD:
            raise HTTPException(413, f"{name}: files can be at most 25 MB.")
        try:
            rows += [(r, name) for r in parse_file(name, f.file.read())]
        except ParseError as e:
            raise HTTPException(400, f"{name}: {e}")
        names.append(name)
    if not rows:
        raise HTTPException(400, "Paste some game names or choose a file first.")
    import_id = str(uuid4())
    with db(write=True) as c:
        insert(c, "imports", {"id": import_id, "name": ", ".join(names)})
        for pos, (r, source) in enumerate(rows):
            data = r["data"]
            data["source"] = data.get("source") or source
            if not r["confirmed"]:
                data["store"] = data["store"] or store.strip()
                data["ownership_type"] = data["ownership_type"] or ownership_type
            insert(c, "import_rows", {
                "id": str(uuid4()), "import_id": import_id, "pos": pos, "title": r["title"], "note": r["note"],
                "state": "confirmed" if r["confirmed"] else "pending",
                "metadata_id": data["metadata_id"] if r["confirmed"] else None, "data": data})
    library.start_matching(import_id)
    return {"id": import_id}


@app.get("/api/imports")
def imports():
    with db() as c:
        out = {i["id"]: dict(i) | {"counts": {}} for i in c.execute("SELECT * FROM imports ORDER BY created_at DESC")}
        for r in c.execute("SELECT import_id, state, count(*) AS n FROM import_rows GROUP BY 1, 2"):
            out[r["import_id"]]["counts"][r["state"]] = r["n"]
        return list(out.values())


@app.get("/api/imports/{id}")
def get_import(id: str):
    with db() as c:
        imp = c.execute("SELECT * FROM imports WHERE id=?", (id,)).fetchone()
        found(imp)
        rows = [dict(r) for r in c.execute("SELECT * FROM import_rows WHERE import_id=? ORDER BY pos", (id,))]
        wanted = set()
        for r in rows:
            r["candidates"], r["data"] = json.loads(r["candidates"]), json.loads(r["data"])
            r["data"].pop("game", None)
            wanted |= {*r["candidates"], r["metadata_id"]}
        metas = {}
        for i in wanted:
            m = c.execute("SELECT json FROM metadata WHERE id=?", (i,)).fetchone()
            if m:
                m = json.loads(m["json"])
                metas[i] = {k: m[k] for k in ("title", "cover_url", "release_date")}
        return dict(imp) | {"rows": rows, "metadata": metas}


@app.patch("/api/import-rows/{id}", status_code=204)
def edit_row(id: str, body: RowPatch):
    changes = body.model_dump(exclude_unset=True, mode="json")
    own = changes.pop("ownership", None)
    with db(write=True) as c:
        row = c.execute("SELECT * FROM import_rows WHERE id=?", (id,)).fetchone()
        found(row)
        if row["state"] == "added":
            raise HTTPException(409, "This game is already in your library. Edit it there.")
        new_id = changes.get("metadata_id")
        if new_id:
            found(c.execute("SELECT 1 FROM metadata WHERE id=?", (new_id,)).fetchone())
            known = json.loads(row["candidates"])
            if new_id not in known:
                changes["candidates"] = [new_id, *known]
        data = json.loads(row["data"])
        if "metadata_id" in changes or "title" in changes:
            data.pop("game", None)  # the backup's own metadata no longer describes this row
        changes["data"] = data | (own or {})
        update(c, "import_rows", id, changes)
        library.mark_duplicates(c, row["import_id"])


@app.post("/api/imports/{id}/retry", status_code=204)
def retry(id: str):
    with db(write=True) as c:
        c.execute("UPDATE import_rows SET state='pending' WHERE import_id=? AND state='failed'", (id,))
    library.start_matching(id)


@app.post("/api/imports/{id}/commit")
def commit(id: str):
    with db(write=True) as c:
        return {"added": library.commit(c, id)}


@app.delete("/api/imports/{id}", status_code=204)
def delete_import(id: str):
    with db(write=True) as c:
        found(c.execute("DELETE FROM imports WHERE id=?", (id,)).rowcount)


@app.get("/api/export.json")
def export_json():
    with db() as c:
        body = json.dumps({"games": library.all_games(c)}, ensure_ascii=False, indent=2)
    return Response(body, media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="game-library-{date.today()}.json"'})


@app.get("/api/export.csv")
def export_csv():
    personal = ("status", "rating", "hours_played", "favorite", "notes")
    own = ("store", "edition", "platform", "purchase_date", "purchase_price", "currency", "ownership_type", "source")
    meta = [f for f in GAME_FIELDS if f != "title"]
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["title", *own, *personal, *meta])
    with db() as c:
        for g in library.all_games(c):
            for o in g["ownerships"] or [{}]:
                w.writerow([g["title"], *(o.get(k) for k in own), *(g[k] for k in personal),
                            *(", ".join(g[k]) if isinstance(g[k], list) else g[k] for k in meta)])
    # The byte order mark makes Excel read the file as UTF-8.
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="game-library-{date.today()}.csv"'})


app.mount("/", StaticFiles(directory=Path(__file__).parent.parent / "web" / "dist", html=True, check_dir=False))

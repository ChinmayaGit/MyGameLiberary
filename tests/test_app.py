import io
import time

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from server import app as app_module
from server import db as db_module
from server import library, parse

GAMES = {
    "steam:1": "Cyberpunk 2077", "steam:2": "The Witcher 3: Wild Hunt", "steam:3": "Prey",
    "steam:4": "Prey", "steam:5": "Pokémon™ & Friends",
}


class FakeSteam:
    down = False

    def search(self, name):
        if self.down:
            raise OSError("offline")
        words = library.norm(name)
        return self.details([i for i, t in GAMES.items() if words in library.norm(t)])

    def details(self, ids):
        return [{"metadata_id": i, "title": GAMES[i], "cover_url": "https://x/c.jpg", "release_date": None,
                 "genres": ["RPG"]} for i in ids if i in GAMES]


@pytest.fixture
def steam(monkeypatch):
    fake = FakeSteam()
    monkeypatch.setattr(library, "provider", fake)
    return fake


@pytest.fixture
def api(tmp_path, monkeypatch, steam):
    monkeypatch.setattr(db_module, "PATH", tmp_path / "library.db")
    with TestClient(app_module.app, base_url="http://localhost") as client:
        yield client


def wait(api, id):
    for _ in range(200):
        imp = api.get(f"/api/imports/{id}").json()
        if id not in library._running:
            return api.get(f"/api/imports/{id}").json()
        time.sleep(0.02)
    raise AssertionError(imp)


def do_import(api, name=None, content=None, **form):
    r = api.post("/api/imports", data=form, files={"files": (name, content)} if name else None)
    assert r.status_code == 201, r.text
    return wait(api, r.json()["id"])


def states(imp):
    return [r["state"] for r in imp["rows"]]


def test_only_single_exact_matches_are_confirmed(api):
    imp = do_import(api, text="1. Cyberpunk 2077\nThe Witcher 3\n- prey\nPokemon and Friends\nBloodborne\n"
                              "Cyberpunk 2077 Ultimate Edition", store="Steam")
    assert states(imp) == ["confirmed", "review", "review", "confirmed", "review", "review"]
    last = imp["rows"][-1]
    assert (last["metadata_id"], last["data"]["edition"]) == ("steam:1", "Ultimate Edition")
    assert api.post(f"/api/imports/{imp['id']}/commit").json() == {"added": 2}
    assert len(api.get("/api/games").json()) == 2


def test_same_game_in_two_stores_is_one_game_and_repeats_are_held_back(api):
    csv = "Game,Store\nCyberpunk 2077,Steam\nCyberpunk 2077,GOG\ncyberpunk 2077,steam\n"
    imp = do_import(api, "a.csv", csv)
    assert states(imp) == ["confirmed", "confirmed", "duplicate"]
    api.post(f"/api/imports/{imp['id']}/commit")
    again = do_import(api, "a.csv", csv)
    assert states(again) == ["duplicate"] * 3
    assert states(do_import(api, text="Cyberpunk 2077")) == ["duplicate"]
    row = again["rows"][0]["id"]
    api.patch(f"/api/import-rows/{row}", json={"keep_duplicate": True})
    assert api.post(f"/api/imports/{again['id']}/commit").json() == {"added": 1}
    [game] = api.get("/api/games").json()
    assert sorted(o["store"] for o in game["ownerships"]) == ["GOG", "Steam", "Steam"]
    assert game["ownerships"][0]["source"] == "a.csv"


def test_correcting_a_match_by_hand(api):
    imp = do_import(api, text="The Witcher 3\nBloodborne", store="GOG")
    witcher, blood = imp["rows"]
    api.patch(f"/api/import-rows/{witcher['id']}", json={
        "metadata_id": "steam:2", "state": "confirmed",
        "ownership": {"store": "GOG", "purchase_price": 499, "currency": "INR", "purchase_date": "2024-01-10"}})
    api.patch(f"/api/import-rows/{blood['id']}", json={"metadata_id": None, "state": "confirmed"})
    api.post(f"/api/imports/{imp['id']}/commit")
    games = {g["title"]: g for g in api.get("/api/games").json()}
    assert set(games) == {"The Witcher 3: Wild Hunt", "Bloodborne"}
    assert games["The Witcher 3: Wild Hunt"]["ownerships"][0]["purchase_price"] == 499
    assert api.patch(f"/api/import-rows/{blood['id']}", json={"state": "skipped"}).status_code == 409


def test_offline_lookup_fails_visibly_and_can_be_retried(api, steam):
    steam.down = True
    imp = do_import(api, text="Cyberpunk 2077")
    assert states(imp) == ["failed"]
    assert api.get("/api/search?q=prey").status_code == 502
    steam.down = False
    api.post(f"/api/imports/{imp['id']}/retry")
    assert states(wait(api, imp["id"])) == ["confirmed"]


def test_json_backup_restores_everything_without_network(api, steam):
    api.get("/api/search?q=cyberpunk")
    api.post("/api/games", json={"title": "x", "metadata_id": "steam:1", "ownership": {
        "store": "Epic", "edition": "Gold", "purchase_price": 9.5, "currency": "EUR", "purchase_date": "2023-02-01"}})
    api.post("/api/games", json={"title": "My Homebrew", "ownership": {"store": "itch.io"}})
    api.post("/api/games", json={"title": "Someday", "status": "wishlist"})
    for g in api.get("/api/games").json():
        api.patch(f"/api/games/{g['id']}", json={"rating": 8, "notes": "Größe", "favorite": True, "hours_played": 12.5})
    backup = api.get("/api/export.json").content

    def content():
        out = []
        for g in api.get("/api/games").json():
            own = [{k: v for k, v in o.items() if k not in ("id", "game_id")} for o in g["ownerships"]]
            out.append({k: v for k, v in g.items() if k not in ("id", "added_at")} | {"ownerships": own})
        return sorted(out, key=lambda g: g["title"])

    before = content()
    assert set(states(do_import(api, "backup.json", backup))) == {"duplicate"}
    for g in api.get("/api/games").json():
        api.delete(f"/api/games/{g['id']}")
    steam.down = True
    imp = do_import(api, "backup.json", backup)
    assert api.post(f"/api/imports/{imp['id']}/commit").json() == {"added": 3}
    assert content() == before


def test_csv_export_can_be_imported_again(api):
    api.post("/api/games", json={"title": "Homebrew, the “game”", "ownership": {"store": "itch.io", "purchase_price": 3}})
    [row] = parse.from_csv(api.get("/api/export.csv").content)
    assert row["title"] == "Homebrew, the “game”"
    assert (row["data"]["store"], row["data"]["purchase_price"]) == ("itch.io", 3)


def test_manual_add_refuses_a_repeat_and_bad_values(api):
    body = {"title": "Tetris", "ownership": {"store": "GOG"}}
    assert api.post("/api/games", json=body).status_code == 201
    assert api.post("/api/games", json=body).status_code == 409
    assert api.post("/api/games", json={"title": "T", "ownership": {"purchase_price": -1}}).status_code == 422
    assert api.post("/api/games", json={"title": "  "}).status_code == 422
    assert api.get("/api/games", headers={"host": "evil.example"}).status_code == 400


def test_excel(api):
    book = Workbook()
    book.active.append(["My purchases"])
    book.active.append(["Product name", "Price", "Order date"])
    book.active.append([2048, 1299.5, "13/02/2024"])
    book.active.append(["Prey", "₹1,299.00", "03/04/2024"])
    buf = io.BytesIO()
    book.save(buf)
    a, b = parse.from_xlsx(buf.getvalue())
    assert (a["title"], a["data"]["purchase_price"], a["data"]["purchase_date"]) == ("2048", 1299.5, "2024-02-13")
    assert (b["data"]["purchase_price"], b["data"]["currency"], b["data"]["purchase_date"]) == (1299, "INR", "2024-04-03")


def test_unclear_values_are_reported_not_guessed():
    [row] = parse.from_csv(b"Title,Date,Price\nPrey,03/04/2024,-5\n")
    assert row["data"]["purchase_date"] is None and row["data"]["purchase_price"] is None
    assert "03/04/2024" in row["note"] and "-5" in row["note"]


@pytest.mark.parametrize("raw,price,currency", [
    ("$59.99", 59.99, "USD"), ("1.299,00 €", 1299, "EUR"), ("1,299", 1299, None), ("Free", 0, None),
    ("INR 499", 499, "INR"), ("1 299,50", 1299.5, None), ("", None, None),
])
def test_prices(raw, price, currency):
    assert parse.parse_price(raw)[:2] == (price, currency)


@pytest.mark.parametrize("name,raw", [
    ("a.csv", b"Foo,Bar\n1,2\n"), ("a.xlsx", b"nope"), ("a.json", b"{"), ("a.json", b"3"), ("a.png", b"nope"),
    ("a.exe", b""), ("a.txt", b"  \n"),
])
def test_bad_files_get_a_readable_error(api, name, raw):
    r = api.post("/api/imports", files={"files": (name, raw)})
    assert r.status_code == 400 and r.json()["detail"].startswith(name)

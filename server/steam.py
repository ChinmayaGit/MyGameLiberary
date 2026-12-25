"""Metadata provider. To switch provider, write a module with the same search() and details()."""
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from functools import lru_cache

ASSETS = "https://shared.akamai.steamstatic.com/store_item_assets/"
# Steam only offers free-form tags in bulk; these are the ones that name a genre.
GENRES = {
    "Action", "Adventure", "RPG", "Strategy", "Simulation", "Racing", "Sports", "Casual", "Indie",
    "Puzzle", "Platformer", "Shooter", "Horror", "Fighting", "Survival", "Stealth", "Visual Novel",
    "Massively Multiplayer", "Roguelike", "Metroidvania", "Card Game", "Tower Defense", "Rhythm",
}


def _get(url, params):
    req = urllib.request.Request(f"{url}?{urllib.parse.urlencode(params)}", headers={"User-Agent": "game-library"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if attempt == 3 or (e.code != 429 and e.code < 500):
                raise
        except (OSError, ValueError):
            if attempt == 3:
                raise
        time.sleep(2 ** attempt)


@lru_cache(1)
def _genre_tags():
    tags = _get("https://api.steampowered.com/IStoreService/GetTagList/v1/", {"language": "english"})
    return {t["tagid"]: t["name"] for t in tags["response"]["tags"] if t["name"] in GENRES}


CONTEXT = {"language": "english", "country_code": "US"}
WANTED = {"include_assets": True, "include_release": True, "include_basic_info": True, "include_platforms": True,
          "include_tag_count": 20}


def _games(service, query):
    found = _get(f"https://api.steampowered.com/{service}/v1/",
                 {"input_json": json.dumps(query | {"context": CONTEXT, "data_request": WANTED})})
    return [_parse(i) for i in found["response"].get("store_items", [])
            if i.get("success") == 1 and i.get("type") == 0 and i.get("name")]


def search(name):
    """Metadata of likely matches, best first."""
    return _games("IStoreQueryService/SearchSuggestions", {
        "query_name": "game-library", "search_term": name, "max_results": 8,
        "filters": {"type_filters": {"include_games": True}}})


def details(ids):
    """Metadata for known ids. Leaves out ids that are not games."""
    out = []
    for i in range(0, len(ids), 50):
        out += _games("IStoreBrowseService/GetItems", {
            "ids": [{"appid": int(x.removeprefix("steam:"))} for x in ids[i:i + 50]]})
    return out


def _parse(item):
    info, assets, release = item.get("basic_info", {}), item.get("assets", {}), item.get("release", {})

    def art(*keys):
        file = next((assets[k] for k in keys if assets.get(k)), None)
        return ASSETS + assets["asset_url_format"].replace("${FILENAME}", file) if file else None

    released = release.get("original_release_date") or release.get("steam_release_date")
    names = {"windows": "Windows", "mac": "macOS", "steamos_linux": "Linux"}
    return {
        "metadata_id": f"steam:{item['appid']}",
        "title": item["name"],
        "cover_url": art("library_capsule", "header"),
        "background_url": art("library_hero", "header"),
        "description": info.get("short_description"),
        "release_date": datetime.fromtimestamp(released, timezone.utc).date().isoformat() if released else None,
        "website": f"https://store.steampowered.com/app/{item['appid']}",
        "developers": [d["name"] for d in info.get("developers", [])],
        "publishers": [p["name"] for p in info.get("publishers", [])],
        "genres": [_genre_tags()[t] for t in item.get("tagids", []) if t in _genre_tags()][:5],
        "platforms": [v for k, v in names.items() if item.get("platforms", {}).get(k)],
    }

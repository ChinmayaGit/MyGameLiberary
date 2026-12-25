"""Turns uploaded files into rows: {"title", "note", "confirmed", "data"}. No network, no database."""
import csv
import io
import json
import re
from datetime import date, datetime
from functools import lru_cache
from threading import Lock

STATUSES = ("wishlist", "owned", "backlog", "playing", "completed", "completed_100", "dropped", "on_hold")
OWNERSHIP_TYPES = ("purchased", "free", "subscription", "physical", "borrowed")
GAME_FIELDS = ("title", "metadata_id", "cover_url", "background_url", "description", "release_date", "website",
               "developers", "publishers", "genres", "platforms")
LIST_FIELDS = ("developers", "publishers", "genres", "platforms")

ALIASES = {
    "title": "title game name gametitle gamename product productname item itemname",
    "store": "store storefront launcher shop source",
    "platform": "platform system console",
    "edition": "edition version",
    "purchase_date": "purchasedate date purchased datepurchased orderdate acquired dateacquired",
    "purchase_price": "purchaseprice price cost amount paid pricepaid total",
    "currency": "currency",
    "ownership_type": "ownershiptype ownership type license",
    "status": "status completionstatus progress",
    "rating": "rating score myrating",
    "hours_played": "hoursplayed hours playtime",
    "favorite": "favorite favourite",
    "notes": "notes note comment comments",
    "metadata_id": "metadataid",
}
FIELD = {alias: field for field, names in ALIASES.items() for alias in names.split()}
SYMBOLS = {"₹": "INR", "€": "EUR", "£": "GBP", "$": "USD"}
# Words from store and launcher screens that OCR reads next to the game names.
UI_WORDS = {
    "play", "install", "installed", "library", "store", "home", "games", "all games", "my games", "recent",
    "recently played", "friends", "search", "settings", "wishlist", "cart", "add to cart", "buy now", "downloads",
    "community", "profile", "news", "update", "updates", "favorites", "favourites", "collections", "sort by",
    "filter", "filters", "owned", "total", "subtotal", "tax", "order", "date", "price", "receipt", "invoice",
    "view", "more", "details", "sign in", "sign out", "free", "launch", "uncategorized", "ready to install",
    "not installed", "achievements",
}


class ParseError(ValueError):
    pass


def _key(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def _text(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def parse_price(raw):
    """(price, currency, ok). Handles 1,299.00 / 1.299,00 / ₹499 / Free."""
    s = _text(raw)
    if not s:
        return None, None, True
    if s.lower() in ("free", "free to play"):
        return 0.0, None, True
    currency = next((c for sym, c in SYMBOLS.items() if sym in s), None)
    code = re.search(r"\b[A-Z]{3}\b", s)
    if code:
        currency = code[0]
    m = re.fullmatch(r"[^\d\-(]*(\d[\d.,\s]*)[^\d)]*", s)
    if not m:
        return None, currency, False
    n = re.sub(r"[\s,.]+$", "", m[1]).replace(" ", "").replace("\u00a0", "")
    # A last separator followed by one or two digits is the decimal point; any other groups thousands.
    # A real number from Excel or JSON can have more decimals.
    d = re.fullmatch(r"(.*)[.,](\d{1,2})", n) if isinstance(raw, str) else re.fullmatch(r"(.*)\.(\d+)", n)
    whole, cents = (d[1], d[2]) if d else (n, "0")
    return round(float(re.sub(r"[.,]", "", whole) + "." + cents), 2), currency, True


def _parse_date(v, day_first):
    """ISO date, or None when unreadable or when day and month cannot be told apart."""
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    s = _text(v)
    try:
        return datetime.fromisoformat(s).date().isoformat()
    except ValueError:
        pass
    for f in ("%Y/%m/%d", "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%d %b, %Y", "%d %B, %Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(s, f).date().isoformat()
        except ValueError:
            pass
    m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", s)
    if m:
        a, b, y = map(int, m.groups())
        if a != b and day_first is None:
            return None
        try:
            return date(y, b, a).isoformat() if day_first else date(y, a, b).isoformat()
        except ValueError:
            pass
    return None


def _day_first(values):
    """Whether 03/04/2024-style dates in one file start with the day; None when the file does not show it."""
    pairs = [re.match(r"(\d{1,2})[/.-](\d{1,2})[/.-]\d{4}", _text(v)) for v in values]
    first = any(int(p[1]) > 12 for p in pairs if p)
    second = any(int(p[2]) > 12 for p in pairs if p)
    return first if first != second else None


def _choice(v, options):
    k = _key(v)
    extra = {"100completed": "completed_100", "100": "completed_100", "finished": "completed", "beaten": "completed",
             "currentlyplaying": "playing", "freeclaim": "free", "bought": "purchased"}
    return next((o for o in options if _key(o) == k), extra.get(k) if extra.get(k) in options else None)


def _number(v, low, high):
    try:
        n = float(_text(v))
    except ValueError:
        return None
    return n if low <= n <= high else None


def _rows(records):
    """Normalizes dicts that use our field names."""
    day_first = _day_first([r.get("purchase_date") for r in records])
    out = []
    for r in records:
        title = _text(r.get("title"))
        if not title:
            continue
        notes, data = [], {k: _text(r.get(k)) for k in ("store", "edition", "platform", "notes")}
        price, currency, ok = parse_price(r.get("purchase_price"))
        if not ok:
            notes.append(f"Could not read price “{_text(r['purchase_price'])}”.")
        given = _text(r.get("currency")).upper()
        data["purchase_price"] = price
        data["currency"] = given if re.fullmatch("[A-Z]{3}", given) else SYMBOLS.get(given, currency)
        data["purchase_date"] = None
        if _text(r.get("purchase_date")):
            data["purchase_date"] = _parse_date(r["purchase_date"], day_first)
            if not data["purchase_date"]:
                notes.append(f"Date “{_text(r['purchase_date'])}” is unclear. Set it by hand.")
        for field, options in (("status", STATUSES), ("ownership_type", OWNERSHIP_TYPES)):
            data[field] = _choice(r.get(field), options)
            if _text(r.get(field)) and not data[field]:
                notes.append(f"Unknown {field.replace('_', ' ')} “{_text(r[field])}”.")
        rating = _number(r.get("rating"), 1, 10)
        data["rating"] = round(rating) if rating else None
        data["hours_played"] = _number(r.get("hours_played"), 0, 1e6) or 0
        data["favorite"] = _key(r.get("favorite")) in ("1", "true", "yes", "y")
        data["metadata_id"] = _text(r.get("metadata_id")) or None
        data["owned"] = r.get("owned", data["status"] != "wishlist")
        if r.get("game"):
            data["game"] = r["game"]
            data["source"] = _text(r.get("source"))
        out.append({"title": title, "note": " ".join(notes), "confirmed": bool(r.get("game")), "data": data})
    return out


def from_text(text):
    lines = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", line).strip() for line in text.splitlines()]
    return _rows([{"title": line} for line in lines if line])


def _table(rows):
    """Rows of cells, as from CSV or Excel. The header may sit below a few title lines."""
    rows = [r for r in rows if any(_text(c) for c in r)]
    for i, row in enumerate(rows[:10]):
        fields = [FIELD.get(_key(c)) for c in row]
        if "title" in fields:
            index = {f: n for n, f in reversed(list(enumerate(fields))) if f}
            return _rows([{f: r[n] for f, n in index.items() if n < len(r)} for r in rows[i + 1:]])
    if all(sum(bool(_text(c)) for c in r) == 1 for r in rows):
        return _rows([{"title": next(c for c in r if _text(c))} for r in rows])
    raise ParseError("no column named Title, Game or Name was found. Rename the column that holds the game names.")


def _decode(raw):
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def from_csv(raw):
    text = _decode(raw)
    first = next((line for line in text.splitlines() if line.strip()), "")
    delimiter = max(",;\t", key=first.count)
    return _table(list(csv.reader(io.StringIO(text), delimiter=delimiter)))


def from_xlsx(raw):
    from openpyxl import load_workbook
    try:
        book = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception:
        raise ParseError("this is not a readable .xlsx file.")
    out, error = [], None
    for sheet in book.worksheets:
        try:
            out += _table(list(sheet.iter_rows(values_only=True)))
        except ParseError as e:
            error = e
    if not out and error:
        raise error
    return out


def from_json(raw):
    try:
        doc = json.loads(_decode(raw))
    except ValueError:
        raise ParseError("this is not valid JSON.")
    if isinstance(doc, dict):
        doc = doc.get("games") or next((v for v in doc.values() if isinstance(v, list)), None)
    if not isinstance(doc, list):
        raise ParseError("no list of games was found.")
    records = []
    for item in doc:
        if not isinstance(item, dict):
            records.append({"title": item})
            continue
        base = {}
        for k, v in item.items():
            if not isinstance(v, (list, dict)) and FIELD.get(_key(k)):
                base.setdefault(FIELD[_key(k)], v)
        if not isinstance(item.get("ownerships"), list):
            records.append(base)
            continue
        # Our own backup: it already carries the metadata, so it restores without a lookup.
        game = {k: item[k] for k in GAME_FIELDS if item.get(k) and isinstance(item[k], list) == (k in LIST_FIELDS)}
        if not str(game.get("website", "")).startswith("https://"):
            game.pop("website", None)
        for own in [o for o in item["ownerships"] if isinstance(o, dict)] or [None]:
            records.append(base | (own or {}) | {"game": game, "owned": own is not None})
    return _rows(records)


_ocr_lock = Lock()


@lru_cache(1)
def _ocr():
    from rapidocr import RapidOCR
    return RapidOCR()


def from_image(raw):
    try:
        with _ocr_lock:
            result = _ocr()(raw)
    except Exception:
        raise ParseError("this image could not be read.")
    names = []
    for text, score in zip(result.txts or (), result.scores or ()):
        text = text.strip()
        letters = sum(ch.isalpha() for ch in text)
        if score > 0.6 and len(text) >= 3 and letters >= 2 and text.lower() not in UI_WORDS:
            names.append(text)
    if not names:
        raise ParseError("no text was found in this image.")
    rows = _rows([{"title": n} for n in dict.fromkeys(names)])
    for r in rows:
        r["data"]["ocr"] = True
    return rows


def parse_file(name, raw):
    ext = name.rsplit(".", 1)[-1].lower()
    if ext in ("csv", "tsv"):
        rows = from_csv(raw)
    elif ext in ("xlsx", "xlsm"):
        rows = from_xlsx(raw)
    elif ext == "json":
        rows = from_json(raw)
    elif ext == "txt":
        rows = from_text(_decode(raw))
    elif ext in ("png", "jpg", "jpeg", "webp", "bmp"):
        rows = from_image(raw)
    else:
        raise ParseError("this file type is not supported. Use CSV, XLSX, JSON, TXT, PNG, JPG or WEBP.")
    if not rows:
        raise ParseError("no games were found in this file.")
    return rows

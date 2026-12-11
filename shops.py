"""Extra shops for the Pokemon TCG watcher: Centroxogo and El Corte Ingles.

Each scanner returns {product_id: product} with ids prefixed by the shop key
("cx:29827", "eci:A203815790") so they never clash with Continente's ids.
Only pages the shops' robots.txt allows are read:
- Centroxogo forbids /catalogsearch/ and /search/, so its Pokemon category
  page is read instead (Magento, ?p=N pagination).
- El Corte Ingles search lives at /search-nwx/ (allowed); its pages embed
  product JSON with the seller (eci_provider) and cart status. A few focused
  searches are used to keep each check light.
"""
from __future__ import annotations

import html
import json
import math
import os
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

CX_CATEGORY = "https://www.centroxogo.pt/brinquedos-personagem/pokemon.html"
ECI_SEARCH = "https://www.elcorteingles.pt/search-nwx/{page}?s={query}"
# Three focused searches (about 3 requests) instead of all 14 pages of
# "pokemon": a 14-page burst got the watcher temporarily blocked (HTTP 403).
# "cartas pokemon" alone returned every card product the full scan found.
ECI_QUERIES = ("cartas pokemon", "trading card game pokemon", "pokemon tcg")
ECI_DELAY = 5
ECI_SELLER = "El Corte Inglés"
WOOK_SEARCH = "https://www.wook.pt/pesquisa?keyword=pokemon+tcg"
AUCHAN_CATEGORY = ("https://www.auchan.pt/pt/papelaria-livraria-e-experiencias/"
                   "revistas-jornais-e-cromos/cartas-e-cromos-colecionaveis/?sz=96")
TOYSRUS_CATEGORY = "https://www.toysrus.pt/Pokemon/c/Pokemon"
TOYSRUS_PAGE_SIZE = 40
NAMES = {"cx": "Centroxogo", "eci": "El Corte Inglés", "wook": "Wook", "auchan": "Auchan", "toysrus": "Toys\"R\"Us"}
# Shops whose complete scan drops sold-out items: an in-stock product that
# disappears is recorded as out of stock. Wook's search is a single page of
# results, so a product falling off it says nothing about its stock.
MISSING_IS_SOLD_OUT = {"cx", "eci", "toysrus"}

CARD_WORDS = {"tcg", "cartas", "carta", "saqueta", "saquetas", "booster", "boosters",
              "blister", "deck", "tin", "tins", "etb"}
CARD_PHRASES = ("trading card", "elite trainer", "elite trainex")


class ShopError(Exception):
    pass


def words(text):
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return plain, set(re.findall(r"[a-z0-9]+", plain))


def card_product(name):
    """Pokemon plus a word that marks a trading-card product.

    Other shops do not name cards like Continente ("Pokemon - Cartas TCG ..."),
    e.g. "Pokemon Mega Evolution Delta Reign 1 saqueta (EN)" or
    "Trading Card Game Pokemon: Delta Reign - Booster".
    """
    plain, found = words(name)
    if "pokemon" not in found:
        return False
    return bool(found & CARD_WORDS) or any(p in plain for p in CARD_PHRASES)


def shop_of(pid):
    return pid.split(":", 1)[0] if ":" in str(pid) else "continente"


# ---------------------------------------------------------------- Centroxogo

def parse_centroxogo(page):
    """Return (products, next_page_url) from one category page."""
    blocks = page.split('<li class="item product product-item">')[1:]
    products = {}
    for block in blocks:
        pid = re.search(r'id="product-item-info_(\d+)"', block)
        link = re.search(r'<a class="product-item-link"\s+href="(https://www\.centroxogo\.pt/[^"]+\.html)"[^>]*>\s*(.*?)\s*</a>', block, re.S)
        if not pid or not link:
            raise ShopError("Centroxogo product layout changed")
        name = html.unescape(re.sub(r"<[^>]+>", "", link.group(2))).strip()
        price = re.search(r'data-price-type="finalPrice"[^>]*data-price-amount="([\d.]+)"', block) \
            or re.search(r'data-price-amount="([\d.]+)"', block)
        if 'class="stock unavailable"' in block:
            in_stock = False
        elif 'data-role="tocart-form"' in block:
            in_stock = True
        else:
            in_stock = None
        key = "cx:" + pid.group(1)
        products[key] = {"id": key, "shop": "cx", "name": name,
                         "price": float(price.group(1)) if price else None,
                         "url": link.group(1), "in_stock": in_stock}
    nxt = re.search(r'<a class="action\s+next"\s+href="([^"]+)"', page)
    return products, html.unescape(nxt.group(1)) if nxt else None


def scan_centroxogo(fetch, delay=1.5, max_pages=6):
    products, url, seen = {}, CX_CATEGORY, set()
    for _ in range(max_pages):
        if url in seen or not url.startswith(CX_CATEGORY):
            raise ShopError("Centroxogo pagination went somewhere unexpected")
        seen.add(url)
        found, nxt = parse_centroxogo(fetch(url))
        if not found:
            raise ShopError("Centroxogo category page had no products")
        products.update(found)
        if not nxt:
            break
        url = nxt
        time.sleep(delay)
    else:
        raise ShopError("Centroxogo page limit reached")
    return {k: p for k, p in products.items() if card_product(p["name"])}, len(seen)


# ---------------------------------------------------------- El Corte Ingles

def parse_eci(page):
    """Return (products, total_pages) from one search page's embedded JSON."""
    total = re.search(r'"current_page":\s*(\d+),[^}]*?"total_pages":\s*(\d+)', page)
    if not total:
        raise ShopError("El Corte Ingles search layout changed")
    decoder, products = json.JSONDecoder(), {}
    for match in re.finditer(r'\{"brand":', page):
        try:
            item, _ = decoder.raw_decode(page, match.start())
        except ValueError:
            continue
        if not isinstance(item, dict) or "code_a" not in item or "name" not in item:
            continue
        code = str(item["code_a"])
        if not re.fullmatch(r"A\d+", code):
            continue
        link = re.search(r'href="(/[a-z0-9-]+/' + code + r'-[^"?]*/)', page)
        status = str(item.get("status") or "").upper()
        key = "eci:" + code
        products[key] = {
            "id": key, "shop": "eci", "name": item["name"],
            "price": (item.get("price") or {}).get("f_price"),
            "url": "https://www.elcorteingles.pt" + link.group(1) if link else
                   "https://www.elcorteingles.pt/search-nwx/?s=" + code,
            "seller": item.get("eci_provider"),
            "in_stock": True if status in ("ADD", "RESERVE") else None,
            "preorder": status == "RESERVE",
        }
    return products, int(total.group(2))


def scan_eci(fetch, delay=1.5, max_pages=5):
    products, requests_made = {}, 0
    for query in ECI_QUERIES:
        page_no, total = 1, 1
        while page_no <= total:
            if page_no > max_pages:
                raise ShopError("El Corte Ingles page limit reached")
            if requests_made:
                time.sleep(max(delay, ECI_DELAY))
            url = ECI_SEARCH.format(page="" if page_no == 1 else f"{page_no}/",
                                    query=urllib.parse.quote_plus(query))
            found, total = parse_eci(fetch(url))
            requests_made += 1
            products.update(found)
            page_no += 1
    if not products:
        raise ShopError("El Corte Ingles searches returned no products")
    sold_by_eci = {k: p for k, p in products.items()
                   if p.get("seller") == ECI_SELLER and card_product(p["name"])}
    return sold_by_eci, requests_made


# ------------------------------------------------------------------- Wook

def parse_wook(page):
    """Wook search results: each item says DISPONÍVEL or ESGOTADO OU NÃO DISPONÍVEL."""
    if 'class="results' not in page:
        raise ShopError("Wook search layout changed")
    products = {}
    for item in page.split('<li class="product d-flex">')[1:]:
        tag = re.search(r'<a\s[^>]*class="cover"[^>]*>', item)
        href = re.search(r'href="(/(?:merchandising|jogos-e-brinquedos)/[^"]+/(\d+))"', tag.group(0)) if tag else None
        label = re.search(r'aria-label="([^"]+)"', tag.group(0)) if tag else None
        if not href or not label:
            continue  # books and other non-merchandise results
        text = html.unescape(re.sub(r"<[^>]+>", " ", item))
        upper = text.upper()
        if "ESGOTADO" in upper or "NÃO DISPONÍVEL" in upper:
            in_stock = False
        elif "DISPONÍVEL" in upper or "PRÉ-LANÇAMENTO" in upper or "PRÉ-VENDA" in upper:
            in_stock = True
        else:
            in_stock = None
        prices = [float(x.replace(".", "").replace(",", ".")) for x in re.findall(r"(\d{1,4},\d{2})\s*€", text)]
        key = "wook:" + href.group(2)
        products[key] = {"id": key, "shop": "wook", "name": html.unescape(label.group(1)).strip(),
                         "price": min(prices) if prices else None,
                         "url": "https://www.wook.pt" + href.group(1), "in_stock": in_stock,
                         "preorder": "PRÉ-LANÇAMENTO" in upper or "PRÉ-VENDA" in upper}
    return products


def scan_wook(fetch, delay=1.5):
    products = parse_wook(fetch(WOOK_SEARCH))
    if not products:
        raise ShopError("Wook search had no products")
    return {k: p for k, p in products.items() if card_product(p["name"])}, 1


# ----------------------------------------------------------------- Auchan

def parse_auchan(page):
    """Auchan collectible cards category (its robots.txt disallows search)."""
    tiles = page.split('class="product-tile auc-product-tile')[1:]
    if not tiles:
        raise ShopError("Auchan category layout changed")
    products = {}
    for tile in tiles:
        data = re.search(r'data-gtm="([^"]+)"', tile)
        if not data:
            raise ShopError("Auchan product data missing")
        info = json.loads(html.unescape(data.group(1)))
        pid = str(info.get("id") or "")
        if not re.fullmatch(r"\d+", pid):
            raise ShopError("Auchan product id missing")
        link = re.search(r'href="((?:https://www\.auchan\.pt)?/pt/[^"]+?\.html)"', tile)
        if "unavailable" in tile:
            in_stock = False
        elif "auc-js-add-to-cart" in tile:
            in_stock = True
        else:
            in_stock = None
        url = link.group(1) if link else None
        if url and url.startswith("/"):
            url = "https://www.auchan.pt" + url
        key = "auchan:" + pid
        products[key] = {"id": key, "shop": "auchan", "name": info.get("name", "").strip(),
                         "price": float(info["price"]) if info.get("price") else None,
                         "url": url or AUCHAN_CATEGORY, "in_stock": in_stock}
    total = re.search(r"de\s*(\d+)\s*resultados", page)
    if total and len(products) < int(total.group(1)):
        raise ShopError(f"Auchan returned {len(products)} of {total.group(1)} products")
    return products


def scan_auchan(fetch, delay=1.5):
    products = parse_auchan(fetch(AUCHAN_CATEGORY))
    return {k: p for k, p in products.items() if card_product(p["name"])}, 1


# ---------------------------------------------------------------- Toys"R"Us

def relay_fetch(url, timeout=45):
    """Fetch a Toys"R"Us page through the European fetcher (relay/ on Vercel).

    Toys"R"Us Portugal answers HTTP 451 to GitHub's US runners; the fetcher
    runs in Paris and only fetches www.toysrus.pt pages for holders of the token."""
    base, token = os.environ.get("TOYSRUS_RELAY_URL", "").rstrip("/"), os.environ.get("RELAY_TOKEN", "")
    if not base.startswith("https://") or not token:
        raise ShopError("Toys\"R\"Us fetcher not configured (TOYSRUS_RELAY_URL / RELAY_TOKEN)")
    request = urllib.request.Request(base + "/api/fetch?url=" + urllib.parse.quote(url, safe=""),
                                     headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raise ShopError(f"Toys\"R\"Us fetch returned HTTP {exc.code}") from exc


def parse_toysrus(page):
    """Return (products, total_count) from one Pokemon category page.
    Its robots.txt disallows /search*, so the Pokemon category is used."""
    total = re.search(r"([\d.]+)\s+produtos", page)
    if not total:
        raise ShopError("Toys\"R\"Us category layout changed")
    products = {}
    for tile in page.split('class="product-item ')[1:]:
        state = tile[:tile.find('"')].split()
        code = re.search(r'data-product-code="([A-Z0-9]+)"', tile)
        href = re.search(r'href="(/[^"]+/p/([A-Z0-9]+))"', tile)
        name = re.search(r'(?:title|aria-label|alt)="([^"]{8,})"', tile)
        if not code or not href or not name:
            raise ShopError("Toys\"R\"Us product layout changed")
        prices = [float(x.replace(".", "").replace(",", ".")) for x in re.findall(r"(\d{1,4},\d{2})\s*€", tile)]
        if "birch-product-inStock" in state:
            in_stock = True
        elif any(c.startswith("birch-product-") for c in state):
            in_stock = False
        else:
            in_stock = None
        key = "toysrus:" + code.group(1)
        products[key] = {"id": key, "shop": "toysrus", "name": html.unescape(name.group(1)).strip(" \u3164"),
                         "price": min(prices) if prices else None,
                         "url": "https://www.toysrus.pt" + html.unescape(href.group(1)), "in_stock": in_stock}
    return products, int(total.group(1).replace(".", ""))


def scan_toysrus(fetch=None, delay=1.5, max_pages=10, relay=relay_fetch):
    products, page_no, pages = {}, 0, 1
    while page_no < pages:
        if page_no >= max_pages:
            raise ShopError("Toys\"R\"Us page limit reached")
        if page_no:
            time.sleep(max(delay, 3))
        url = TOYSRUS_CATEGORY + (f"?q=%3Arelevance&page={page_no}" if page_no else "")
        found, total = parse_toysrus(relay(url))
        if not found:
            raise ShopError("Toys\"R\"Us category page had no products")
        products.update(found)
        pages = math.ceil(total / TOYSRUS_PAGE_SIZE)
        page_no += 1
    if len(products) < total * 0.9:
        raise ShopError(f"Toys\"R\"Us returned {len(products)} of {total} products")
    return {k: p for k, p in products.items() if card_product(p["name"])}, page_no


# ------------------------------------------- Pokemon Center UK queue (via Galar Alerts)

GALAR_PAGE = "https://galaralerts.com/pokemon-drops-today-uk"
POKEMON_CENTER_UK = "https://www.pokemoncenter.com/en-gb"


def parse_pc_queue(page):
    """Return (live, status_line) from Galar Alerts' public "Live right now" line.

    Pokemon Center itself blocks bots, so the watcher never contacts it; Galar
    Alerts is a free fan-run service whose robots.txt allows all crawlers."""
    m = re.search(r"<h2>\s*Live right now\s*</h2>\s*<p[^>]*>(.*?)</p>", page, re.S | re.I)
    if not m:
        raise ShopError("Galar Alerts page layout changed")
    line = html.unescape(re.sub(r"<[^>]+>", " ", m.group(1)))
    line = re.sub(r"\s+", " ", line).strip()
    return not line.lower().startswith("no queue is live"), line


def check_pc_queue(fetch):
    return parse_pc_queue(fetch(GALAR_PAGE))


SCANNERS = {
    # key: (scanner, minimum seconds between scans)
    "cx": (scan_centroxogo, 0),
    "eci": (scan_eci, 9 * 60),
    "wook": (scan_wook, 0),
    "auchan": (scan_auchan, 0),
    # 5 pages through the fetcher, so at most every 10 minutes.
    "toysrus": (scan_toysrus, 9 * 60),
}

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import shops as s
import watcher as w


def cx_item(pid, name, price, available=True):
    action = ('<form data-role="tocart-form" data-product-sku="X" action="https://www.centroxogo.pt/checkout/cart/add/">'
              if available else '<div class="stock unavailable"> <span>Esgotado</span></div>')
    slug = name.lower().replace(" ", "-")
    return (f'<li class="item product product-item"> <div class="product-item-info" id="product-item-info_{pid}" data-container="product-grid">'
            f'<strong class="product name product-item-name"> <a class="product-item-link" '
            f'href="https://www.centroxogo.pt/brinquedos-personagem/pokemon/{slug}.html"> {name} </a> </strong>'
            f'<span data-price-amount="{price}" data-price-type="finalPrice" class="price-wrapper">{price} €</span>'
            f'<div class="product actions product-item-actions"><div class="actions-primary">{action}</div></div></div></li>')


def cx_page(items, next_url=None):
    nav = f'<li class="item pages-item-next"><a class="action  next" href="{next_url}" title="Seguinte">' if next_url else ""
    return "<ol class=\"products list items product-items\">" + "".join(items) + "</ol>" + nav


def eci_page(items, page=1, total=1):
    blobs, links = [], []
    for code, name, status, seller in items:
        blobs.append(json.dumps({"brand": "Pokémon", "category": ["Brinquedos"], "code_a": code,
                                 "eci_provider": seller, "name": name,
                                 "price": {"currency": "EUR", "f_price": 9.99}, "status": status}, ensure_ascii=False))
        links.append(f'<a href="/brinquedos/{code}-{name.lower().replace(" ", "-")}/?parentCategoryId=1&amp;color=x">x</a>')
    layer = json.dumps([{"page": {"current_page": page, "items_per_page": 12, "total_pages": total, "type": "serps"}}])
    return f"<script>dataLayer = {layer};</script>" + "".join(links) + "<script>var s = {\"products\":[" + ",".join(blobs) + "]};</script>"


_no_queue = patch.object(s, "check_pc_queue", return_value=(False, "No queue is live right now."))


def setUpModule():
    _no_queue.start()


def tearDownModule():
    _no_queue.stop()


GALAR = ('<section class="section"><div class="wrap"><h2>Live right now</h2>'
         '<p class="muted" style="margin-top:.8rem">{}</p></div></section>')


class PokemonCenterQueueTests(unittest.TestCase):
    def test_parses_the_live_line(self):
        live, line = s.parse_pc_queue(GALAR.format("No queue is live right now. When Pokémon Center UK opens one, "
                                                   "this line changes within a minute."))
        self.assertFalse(live)
        live, line = s.parse_pc_queue(GALAR.format("Pokémon Center UK queue is <strong>live</strong> now (opened 19:02)."))
        self.assertTrue(live)
        self.assertEqual(line, "Pokémon Center UK queue is live now (opened 19:02).")
        with self.assertRaises(s.ShopError):
            s.parse_pc_queue("<html>changed</html>")

    def test_alerts_once_per_queue_and_retries_a_failed_alert(self):
        sent = []
        def send(config, title, message, url=None, priority=3):
            if fail[0]:
                raise OSError("offline")
            sent.append((title, url, priority))
            return "ok"
        fail = [False]
        state = {}
        statuses = [(False, "No queue"), (True, "Queue live"), (True, "Queue live"), (False, "No queue"), (True, "Queue live")]
        with patch.object(w, "notify", side_effect=send):
            for live, line in statuses:
                with patch.object(w.shops, "check_pc_queue", return_value=(live, line)):
                    w.watch_pc_queue({}, state)
            self.assertEqual(len(sent), 2)
            self.assertEqual(sent[0], ("Pokemon Center UK queue is LIVE!", s.POKEMON_CENTER_UK, 5))
            fail[0] = True
            state = {}
            with patch.object(w.shops, "check_pc_queue", return_value=(True, "Queue live")):
                w.watch_pc_queue({}, state)
            self.assertFalse(state["pc_queue"].get("live"))
            fail[0] = False
            with patch.object(w.shops, "check_pc_queue", return_value=(True, "Queue live")):
                w.watch_pc_queue({}, state)
            self.assertEqual(len(sent), 3)
            self.assertTrue(state["pc_queue"]["live"])

    def test_galar_failure_is_only_a_warning(self):
        state = {}
        with patch.object(w.shops, "check_pc_queue", side_effect=s.ShopError("down")), patch.object(w, "notify") as send:
            w.watch_pc_queue({}, state)
            w.watch_pc_queue({"pc_queue": False}, state)
        send.assert_not_called()
        self.assertEqual(state["pc_queue"]["errors"], 1)


class CardRuleTests(unittest.TestCase):
    def test_card_products_match_shop_naming(self):
        for name in ["Pokémon TCG Delta Reign Elite Trainex Box (EN)", "Pokémon Mega Evolution Delta Reign 1 saqueta (EN)",
                     "Trading Card Game Pokémon: Delta Reign - Booster - Pokémon - Envio Aleatório",
                     "Pokémon Premium Blister Delta Reign", "Pokémon TCG 30th Mini Tins Inglês",
                     "Pokémon - Cartas TCG Binder Collection 30 Anos"]:
            self.assertTrue(s.card_product(name), name)
        for name in ["Pokémon figuras pack combate Glaceon", "Mochila escolar Pokémon 45 cm", "Lego Pokémon Arcanine",
                     "Pokémon Legends Arceus - Nintendo Switch", "Elite Trainer Box Lorcana", "Pokémon Caixa de Sandes"]:
            self.assertFalse(s.card_product(name), name)


class CentroxogoTests(unittest.TestCase):
    def test_parses_stock_and_keeps_only_cards(self):
        page1 = cx_page([cx_item(1, "Pokémon TCG Delta Reign Booster Bundle (EN)", "39.99"),
                         cx_item(2, "Pokémon TCG 30th Celebration Binder Collection", "69.99", available=False),
                         cx_item(3, "Lego Pokémon Pikachu e pokébola", "199.99")],
                        next_url=s.CX_CATEGORY + "?p=2")
        page2 = cx_page([cx_item(4, "Pokémon Mega Evolution Delta Reign 1 saqueta (EN)", "6.99")])
        pages = {s.CX_CATEGORY: page1, s.CX_CATEGORY + "?p=2": page2}
        with patch.object(s.time, "sleep"):
            products, count = s.scan_centroxogo(pages.__getitem__)
        self.assertEqual(count, 2)
        self.assertEqual(set(products), {"cx:1", "cx:2", "cx:4"})
        self.assertIs(products["cx:1"]["in_stock"], True)
        self.assertIs(products["cx:2"]["in_stock"], False)
        self.assertEqual(products["cx:1"]["price"], 39.99)
        self.assertTrue(products["cx:1"]["url"].startswith("https://www.centroxogo.pt/"))

    def test_layout_change_raises(self):
        with self.assertRaises(s.ShopError):
            s.scan_centroxogo(lambda url: "<html>nothing here</html>")
        with self.assertRaises(s.ShopError):
            s.scan_centroxogo(lambda url: cx_page([cx_item(1, "Pokémon TCG Box", "1")], next_url="https://evil.example/"))


class ElCorteInglesTests(unittest.TestCase):
    def test_reads_all_pages_and_keeps_eci_sold_cards(self):
        p1 = eci_page([("A1", "Trading Card Game Pokémon: Delta Reign - Booster", "ADD", "El Corte Inglés"),
                       ("A2", "Pokémon Caixa de Sandes", "ADD", "El Corte Inglés")], page=1, total=2)
        p2 = eci_page([("A3", "Pokémon TCG Elite Trainer Box", "RESERVE", "El Corte Inglés"),
                       ("A4", "Pokémon TCG Booster Box", "ADD", "Loja Parceira")], page=2, total=2)
        empty = eci_page([], page=1, total=1)
        q = "cartas+pokemon"
        pages = {s.ECI_SEARCH.format(page="", query=q): p1, s.ECI_SEARCH.format(page="2/", query=q): p2}
        fetch = lambda url: pages.get(url, empty)
        with patch.object(s.time, "sleep") as pause:
            products, count = s.scan_eci(fetch)
        self.assertEqual(count, 4)  # 2 pages of the first search + 1 page each of the others
        self.assertTrue(all(call.args[0] >= 5 for call in pause.call_args_list))
        self.assertEqual(set(products), {"eci:A1", "eci:A3"})
        self.assertTrue(products["eci:A3"]["preorder"])
        self.assertIs(products["eci:A1"]["in_stock"], True)
        self.assertTrue(products["eci:A1"]["url"].startswith("https://www.elcorteingles.pt/brinquedos/A1-"))

    def test_missing_page_data_raises(self):
        with self.assertRaises(s.ShopError):
            s.scan_eci(lambda url: "<html></html>")


def wook_item(pid, name, status, price=None, kind="merchandising"):
    money = f'<span class="price">{price} €</span>' if price else ""
    return (f'<li class="product d-flex"> <div class="d-flex flex"> <a target="_self"\n class="cover"\n'
            f' href="/{kind}/{name.lower().replace(" ", "-")}/{pid}" aria-label="{name}" tabindex="-1"></a>'
            f'<div class="info">{money}<span class="status">{status}</span></div></div></li>')


def auchan_tile(pid, name, price, available=True):
    gtm = json.dumps({"name": name, "id": str(pid), "price": str(price), "brand": "POKÉMON"}).replace('"', "&quot;")
    state = ('<button type="button" class="auc-button__circle auc-js-add-to-cart">' if available
             else '<div class="auc-product-tile--unavailable">')
    return (f'<div class="product-tile auc-product-tile auc-js-product-tile " data-pid="{pid}" data-gtm="{gtm}">'
            f'<a href="/pt/papelaria/cartas/{pid}.html">x</a>{state}</div>')


class WookTests(unittest.TestCase):
    def test_reads_stock_and_skips_books(self):
        page = ('<ul class="results d-flex">' + wook_item(1, "Cartas Pokémon TCG - Mega Brave Booster (JP)", "DISPONÍVEL", "7,99")
                + wook_item(2, "Pokémon TCG: Stacking Tin 2025 (Sortido)", "ESGOTADO OU NÃO DISPONÍVEL")
                + wook_item(3, "How To Play Pokemon Tcg", "ESGOTADO OU NÃO DISPONÍVEL", kind="livro") + "</ul>")
        products, count = s.scan_wook(lambda url: page)
        self.assertEqual(set(products), {"wook:1", "wook:2"})
        self.assertIs(products["wook:1"]["in_stock"], True)
        self.assertEqual(products["wook:1"]["price"], 7.99)
        self.assertIs(products["wook:2"]["in_stock"], False)
        self.assertTrue(products["wook:1"]["url"].startswith("https://www.wook.pt/merchandising/"))

    def test_layout_change_raises(self):
        with self.assertRaises(s.ShopError):
            s.scan_wook(lambda url: "<html></html>")


class AuchanTests(unittest.TestCase):
    def test_reads_category_and_keeps_pokemon_cards(self):
        page = ("<div>1 - 3 de 3 resultados</div>" + auchan_tile(4093631, "PACK 1 BOOSTER POKÉMON DELTA REIGN MODELOS SORTIDOS", 5.99)
                + auchan_tile(4073715, "SAQUETA DRAGON BALL DAIMA TRADING CARDS", 1.00)
                + auchan_tile(4099999, "POKÉMON ELITE TRAINER BOX DELTA REIGN", 69.99, available=False))
        products, _ = s.scan_auchan(lambda url: page)
        self.assertEqual(set(products), {"auchan:4093631", "auchan:4099999"})
        self.assertIs(products["auchan:4093631"]["in_stock"], True)
        self.assertIs(products["auchan:4099999"]["in_stock"], False)
        self.assertEqual(products["auchan:4093631"]["url"], "https://www.auchan.pt/pt/papelaria/cartas/4093631.html")

    def test_incomplete_category_raises(self):
        page = "<div>1 - 1 de 30 resultados</div>" + auchan_tile(1, "POKÉMON BOOSTER", 5.99)
        with self.assertRaises(s.ShopError):
            s.scan_auchan(lambda url: page)


def toys_tile(code, name, price, state="inStock"):
    return (f'<div class="product-item birch-product-{state}" data-product-code="{code}">'
            f'<a href="/{name.replace(" ", "-")}/p/{code}" title="{name}">x</a><span>{price} €</span></div>')


def toys_page(tiles, total):
    return f"<div>{total} produtos</div>" + "".join(tiles)


class ToysRUsTests(unittest.TestCase):
    def test_reads_every_page_through_the_fetcher(self):
        page0 = toys_page([toys_tile(f"K{i}", f"LEGO Pokémon set {i}", "59,99") for i in range(39)]
                          + [toys_tile("K100", "Pokémon - Chaos Rising - Saqueta de cartas (Inglês)", "5,99")], 41)
        page1 = toys_page([toys_tile("K101", "Pokémon - Chaos Rising - Elite Trainer Box (Inglês)", "72,99", "outOfStock")], 41)
        pages = {s.TOYSRUS_CATEGORY: page0, s.TOYSRUS_CATEGORY + "?q=%3Arelevance&page=1": page1}
        with patch.object(s.time, "sleep"):
            products, count = s.scan_toysrus(relay=pages.__getitem__)
        self.assertEqual(count, 2)
        self.assertEqual(set(products), {"toysrus:K100", "toysrus:K101"})
        self.assertIs(products["toysrus:K100"]["in_stock"], True)
        self.assertIs(products["toysrus:K101"]["in_stock"], False)
        self.assertEqual(products["toysrus:K100"]["price"], 5.99)
        self.assertTrue(products["toysrus:K100"]["url"].startswith("https://www.toysrus.pt/"))

    def test_incomplete_or_changed_pages_raise(self):
        with self.assertRaises(s.ShopError):
            s.scan_toysrus(relay=lambda url: "<html>blocked</html>")
        short = toys_page([toys_tile("K1", "Pokémon booster", "5,99")], 30)
        with self.assertRaises(s.ShopError):
            s.scan_toysrus(relay=lambda url: short)

    def test_fetcher_must_be_configured(self):
        with patch.dict(s.os.environ, {"TOYSRUS_RELAY_URL": "", "RELAY_TOKEN": ""}):
            with self.assertRaises(s.ShopError):
                s.relay_fetch(s.TOYSRUS_CATEGORY)


def fake_scanner(results):
    calls = iter(results)
    def scanner(fetch, delay=0):
        value = next(calls)
        if isinstance(value, Exception):
            raise value
        return value, 1
    return scanner


def cont(pid="123", stock=False):
    return {"id": pid, "name": "Pokemon - Cartas TCG Booster", "price": 5.99,
            "url": f"https://www.continente.pt/produto/pokemon-{pid}.html", "in_stock": stock}


def cxp(pid, stock=True):
    return {"id": f"cx:{pid}", "shop": "cx", "name": "Pokémon TCG Booster Bundle", "price": 39.99,
            "url": f"https://www.centroxogo.pt/brinquedos-personagem/pokemon/x-{pid}.html", "in_stock": stock}


class IntegrationTests(unittest.TestCase):
    def run_checks(self, cx_results, runs, eci_results=None):
        scanners = {"cx": (fake_scanner(cx_results), 0)}
        if eci_results is not None:
            scanners["eci"] = (fake_scanner(eci_results), 9 * 60)
        sent, states = [], []
        with tempfile.TemporaryDirectory() as directory, patch.object(w, "ROOT", Path(directory)), \
             patch.object(w.shops, "SCANNERS", scanners), patch.object(w, "scan", return_value=({"123": cont()}, 1)), \
             patch.object(w, "detail", return_value=cont()), \
             patch.object(w, "notify", side_effect=lambda c, t, m, u=None, priority=3: sent.append((t, m)) or "ok"), \
             patch.object(w.time, "sleep"):
            w.save_json(Path(directory) / "state.json", w.plan_events({}, {"123": cont()}))
            clock = 1_000_000.0
            for _ in range(runs):
                with patch.object(w.time, "time", return_value=clock):
                    states.append(w.check_once({}))
                clock += 300
        return sent, states

    def test_new_shop_baseline_then_new_listing_sold_out_and_restock(self):
        sent, states = self.run_checks([{"cx:1": cxp(1)}, {"cx:1": cxp(1), "cx:2": cxp(2)},
                                        {"cx:2": cxp(2)}, {"cx:1": cxp(1), "cx:2": cxp(2)}], runs=4)
        titles = [t for t, _ in sent]
        self.assertEqual(titles, ["Centroxogo: new Pokemon TCG product in stock", "Centroxogo: Pokemon TCG back in stock!"])
        self.assertIs(states[2]["products"]["cx:1"]["in_stock"], False)
        self.assertIn("cx", states[0]["shop_baselines"])
        self.assertNotIn("delivery address", sent[0][1])
        self.assertEqual(states[-1]["last_count"], 1)

    def test_failing_shop_backs_off_and_does_not_stop_continente(self):
        sent, states = self.run_checks([s.ShopError("down")] * 3 + [{"cx:1": cxp(1)}], runs=8)
        self.assertEqual(sent, [])
        # Fails at runs 1, 2 (5 min later) and 4 (10 min later), then waits 20 min.
        self.assertEqual([st["shop_errors"].get("cx") for st in states], [1, 2, 2, 3, 3, 3, 3, 0])
        self.assertIn("123", states[-1]["products"])
        self.assertIn("cx:1", states[-1]["products"])

    def test_wook_item_falling_off_results_is_not_sold_out(self):
        item = {"id": "wook:1", "shop": "wook", "name": "Cartas Pokémon TCG - Booster (JP)", "price": 5.99,
                "url": "https://www.wook.pt/merchandising/x/1", "in_stock": True}
        scanners = {"wook": (fake_scanner([{"wook:1": item}, {}, {"wook:1": item}]), 0)}
        sent = []
        with tempfile.TemporaryDirectory() as directory, patch.object(w, "ROOT", Path(directory)), \
             patch.object(w.shops, "SCANNERS", scanners), patch.object(w, "scan", return_value=({"123": cont()}, 1)), \
             patch.object(w, "detail", return_value=cont()), \
             patch.object(w, "notify", side_effect=lambda *a, **k: sent.append(a[1]) or "ok"), patch.object(w.time, "sleep"):
            w.save_json(Path(directory) / "state.json", w.plan_events({}, {"123": cont()}))
            states = [w.check_once({}) for _ in range(3)]
        self.assertIs(states[1]["products"]["wook:1"]["in_stock"], True)
        self.assertEqual(sent, [])

    def test_el_corte_ingles_waits_ten_minutes_between_scans(self):
        eci = {"eci:A1": {"id": "eci:A1", "shop": "eci", "name": "Pokémon TCG Booster", "price": 5.99,
                          "url": "https://www.elcorteingles.pt/brinquedos/A1-x/", "in_stock": True}}
        sent, states = self.run_checks([{}] * 3, runs=3, eci_results=[eci, eci])
        self.assertIn("eci:A1", states[0]["products"])
        self.assertEqual(states[1]["shop_last_scan"]["eci"], states[0]["shop_last_scan"]["eci"])
        self.assertGreater(states[2]["shop_last_scan"]["eci"], states[0]["shop_last_scan"]["eci"])


if __name__ == "__main__":
    unittest.main()

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ENGINE = Path(__file__).resolve().parents[1] / "ImageCollector/Resources/Engine"
sys.path.insert(0, str(ENGINE))
import bridge
import pagination


class PaginationTests(unittest.TestCase):
    def setUp(self):
        self.engine = bridge.load_engine()
        bridge.Bridge(self.engine).install()
        self.options = SimpleNamespace(name="人物名", page_images=30, sibling_pages=5)
        self.pages = {}
        self.loaded = []
        self.visited = set()
        self.seen = set()
        self.discovery = {"additional_candidates": 0, "errors": []}
        self.pause = patch.object(pagination.time, "sleep")
        self.pause.start()
        self.addCleanup(self.pause.stop)

    def url(self, n):
        return f"https://example.com/beauty/album-2026{'-' + str(n) if n != 1 else ''}.html"

    def metadata(self, n, links=(), title="人物名の写真集"):
        image = f"https://images.example.com/album/photo-{n}.webp"
        return {"title": f"{title}({n})", "headings": [title], "pagination_current": n, "images": [
            {"urls": [image], "description": "人物名の写真", "content": True}
        ], "links": list(links)}

    def link(self, n):
        return {"url": self.url(n), "description": str(n), "pagination": True}

    def expand(self, start=2, error=None):
        def load(page, url, cache):
            self.loaded.append(url)
            value = self.pages[url]
            if isinstance(value, Exception):
                raise value
            if "final_url" in value:
                return value
            return {"metadata": value, "final_url": url}
        seed = {"image_url": f"https://images.example.com/album/photo-{start}.webp",
                "page_url": self.url(start), "title": "人物名の写真集"}
        if error:
            seed["error"] = error
        with patch.object(self.engine, "load_source_page", side_effect=load):
            return list(self.engine.expanded_candidates(iter([seed]), object(), self.options, self.seen,
                                                       self.visited, {}, self.discovery))

    def gallery(self):
        related = [{"url": f"https://example.com/beauty/other-{letter}.html", "description": "人物名の別写真集"}
                   for letter in "abcdef"]
        for n in range(1, 37):
            links = [self.link(i) for i in [1, *range(3, 11), 36] if i != n]
            if n > 1:
                links.append(self.link(n - 1))
            if n < 36:
                links.append(self.link(n + 1))
            self.pages[self.url(n)] = self.metadata(n, [*related, *links])
        for i, link in enumerate(related, 101):
            self.pages[link["url"]] = self.metadata(i, title="人物名の別写真集")
        return related

    def test_reaches_all_36_pages_before_five_related_articles(self):
        related = self.gallery()
        # Saved, excluded and previously seen seed URLs must still lead to the rest of the gallery.
        self.seen.add("https://images.example.com/album/photo-2.webp")
        result = self.expand(error="already known")
        self.assertEqual(result[0]["error"], "already known")
        self.assertEqual(self.loaded[:36], [self.url(n) for n in [2, 1, *range(3, 37)]])
        self.assertEqual(self.loaded[36:], [link["url"] for link in related[:5]])
        self.assertEqual(len(self.loaded), len(set(self.loaded)))
        self.assertEqual(len(result), 1 + 35 + 5)
        self.assertEqual(self.discovery["additional_candidates"], 40)
        self.assertEqual(self.discovery["errors"], [])

    def test_preserves_person_name_check_on_each_page_image(self):
        self.pages[self.url(2)] = self.metadata(2, [self.link(3)], title="写真集")
        self.pages[self.url(3)] = self.metadata(3, title="写真集")
        self.pages[self.url(3)]["images"][0]["description"] = "別人の写真"
        result = self.expand()
        self.assertIn(self.url(3), self.loaded)
        self.assertFalse(any(r["image_url"].endswith("photo-3.webp") for r in result))

    def test_first_page_with_numeric_article_id_and_one_related_slot(self):
        related = self.gallery()
        self.options.sibling_pages = 1
        self.expand(start=1)
        self.assertEqual(self.loaded, [self.url(n) for n in range(1, 37)] + [related[0]["url"]])

    def test_unlimited_related_articles_stay_one_level_deep(self):
        related = self.gallery()
        for link in related:
            self.pages[link["url"]]["links"].append({"url": "https://example.com/beauty/deeper.html", "description": "人物名のさらに別作品"})
        self.options.sibling_pages = -1
        self.expand()
        self.assertEqual(set(self.loaded[36:]), {link["url"] for link in related})
        self.assertNotIn("https://example.com/beauty/deeper.html", self.loaded)

    def test_next_link_to_another_album_is_not_a_page_turn(self):
        other = "https://example.com/beauty/different-album.html"
        data = self.metadata(36, [{"url": other, "description": "下一頁", "rel": "next"}])
        self.assertEqual(pagination.pagination_urls(self.engine, data, self.url(36)), [])

    def test_numeric_article_ids_do_not_walk_into_different_articles(self):
        self.pages[self.url(2)] = self.metadata(2, [self.link(3)])
        self.pages[self.url(3)] = self.metadata(3, [self.link(4)], title="人物名の別の記事")
        result = self.expand()
        self.assertNotIn(self.url(4), self.loaded)
        self.assertFalse(any(r["image_url"].endswith("photo-3.webp") for r in result))

    def test_redirect_to_another_album_does_not_expand_that_album(self):
        self.pages[self.url(2)] = self.metadata(2, [self.link(3)])
        self.pages[self.url(3)] = {"final_url": "https://example.com/beauty/other.html",
                                  "metadata": self.metadata(3, [self.link(4)])}
        result = self.expand()
        self.assertNotIn(self.url(4), self.loaded)
        self.assertFalse(any(r["image_url"].endswith("photo-3.webp") for r in result))

    def test_cycles_known_images_and_one_failed_page_do_not_end_other_branches(self):
        self.pages[self.url(2)] = self.metadata(2, [self.link(3), self.link(4)])
        self.pages[self.url(3)] = ValueError("HTTP 404")
        self.pages[self.url(4)] = self.metadata(4, [self.link(2), self.link(5), self.link(5)])
        self.pages[self.url(5)] = self.metadata(5, [self.link(4)])
        self.seen.add("https://images.example.com/album/photo-4.webp")
        result = self.expand()
        self.assertEqual(self.loaded, [self.url(n) for n in [2, 3, 4, 5]])
        self.assertTrue(any(r["image_url"].endswith("photo-5.webp") for r in result))
        self.assertEqual(self.discovery["errors"][0]["page_url"], self.url(3))

    def test_stop_is_propagated(self):
        self.pages[self.url(2)] = self.metadata(2, [self.link(3)])
        self.pages[self.url(3)] = self.engine.StopRun("stop")
        with self.assertRaises(self.engine.StopRun):
            self.expand()

    def test_page_images_zero_disables_all_expansion(self):
        self.options.page_images = 0
        self.assertEqual(len(self.expand()), 1)
        self.assertEqual(self.loaded, [])

    def test_sibling_zero_disables_links_but_keeps_same_page_images(self):
        self.gallery()
        self.options.sibling_pages = 0
        result = self.expand()
        self.assertEqual(self.loaded, [self.url(2)])
        self.assertEqual(len(result), 2)

    def test_page_image_limit_still_applies_to_each_page(self):
        self.pages[self.url(2)] = self.metadata(2, [self.link(3)])
        self.pages[self.url(3)] = self.metadata(3)
        self.pages[self.url(3)]["images"].extend(self.metadata(n)["images"][0] for n in [4, 5])
        self.options.page_images = 1
        result = self.expand()
        self.assertEqual(len(result), 3)

    def test_relative_number_links_queries_and_nondefault_ports(self):
        root = "https://example.com:8443/album.html?id=xyz&page=2"
        data = {"links": [
            {"url": "?id=xyz&page=3", "description": "3"},
            {"url": "?id=other&page=4", "description": "4"},
            {"url": "https://example.com/album.html?id=xyz&page=5", "description": "5"},
            {"url": "https://external.example/album.html?id=xyz&page=6", "description": "6"},
            {"url": "?id=xyz&page=7", "description": "人物名の別作品"},
            {"url": "http://127.0.0.1/album.html?page=8", "description": "8"},
        ]}
        self.assertEqual(pagination.pagination_urls(self.engine, data, root),
                         ["https://example.com:8443/album.html?id=xyz&page=3"])

    def test_common_file_directory_and_query_formats_reach_every_page(self):
        formats = [
            ("album.html", "album-{}.html"),
            ("album.html", "album_{}.html"),
            ("album.php", "album_{}.php"),
            ("album.html", "album-page-{}.html"),
            ("album.html", "album_pg{}.html"),
            ("album.html", "album-p{}.html"),
            ("index.html", "pg{}.html"),
            ("index.html", "page{}.html"),
            ("index.html", "page_{}.html"),
            ("index.html", "index_{}.html"),
            ("index.html", "index{}.html"),
            ("default.aspx", "default-{}.aspx"),
            ("index.html", "{}.html"),
            ("", "page/{}/"),
            ("", "pages/{}/"),
            ("", "pg/{}/"),
            ("", "p/{}/"),
            ("", "{}/"),
            ("", "page/{}"),
            ("", "pg/{}.html"),
            ("", "pg{}/"),
            ("", "page{}/"),
            ("story/", "story-{}/"),
            ("index.html", "index_00{}.html"),
            ("", "?p={}"),
            ("", "?page={}"),
            ("", "?paged={}"),
            ("", "?pg={}"),
            ("", "?page_no={}"),
            ("", "?page_num={}"),
            ("", "?pageNumber={}"),
            ("", "?pageIndex={}"),
            ("index.php?id=story", "index.php?id=story&page={}"),
        ]
        for first, following in formats:
            with self.subTest(format=following), patch.object(self, "url", side_effect=lambda n: "https://example.com/gallery/" + (first if n == 1 else following.format(n))):
                self.pages = {}; self.loaded = []; self.seen = set(); self.visited = set()
                for n in range(1, 6):
                    links = [self.link(i) for i in range(1, 6) if i != n]
                    self.pages[self.url(n)] = self.metadata(n, links)
                results = self.expand()
                self.assertEqual(self.loaded, [self.url(n) for n in [2, 1, 3, 4, 5]])
                self.assertEqual({r["image_url"] for r in results}, {f"https://images.example.com/album/photo-{n}.webp" for n in range(1, 6)})

    def test_offset_and_zero_based_pages_with_relative_links(self):
        for key in ["offset", "start", "pageIndex"]:
            with self.subTest(key=key):
                root = f"https://example.com/gallery/?id=album&{key}=0"
                step = 20 if key in {"offset", "start"} else 1
                links = [{"url": f"?id=album&{key}={step}", "description": "2"},
                         {"url": f"?id=other&{key}={2 * step}", "description": "3"}]
                self.assertEqual(pagination.pagination_urls(self.engine, {"links": links}, root),
                                 [f"https://example.com/gallery/?id=album&{key}={step}"])

    def test_mixed_formats_and_index_breadcrumb_reach_first_page(self):
        urls = ["https://example.com/gallery/index.html", "https://example.com/gallery/pg2.html",
                "https://example.com/gallery/page/3/", "https://example.com/gallery/?p=4"]
        with patch.object(self, "url", side_effect=lambda n: urls[n - 1]):
            for n in range(1, 5):
                links = [self.link(i) for i in range(1, 5) if i != n]
                if n == 2:
                    links[0]["description"] = "人物名の写真集"
                self.pages[self.url(n)] = self.metadata(n, links)
            self.expand()
        self.assertEqual(self.loaded, [urls[i] for i in [1, 0, 2, 3]])

    def test_new_formats_reject_other_albums_ids_hosts_and_malformed_counters(self):
        for root in ["https://example.com/album/pg2.html", "https://example.com/album/page/2/", "https://example.com/album/?p=2"]:
            with self.subTest(root=root):
                links = [
                    {"url": "https://example.com/other/page/3/", "description": "3"},
                    {"url": "https://other.example/album/pg3.html", "description": "3"},
                    {"url": "https://example.com/album/?p=3&id=other", "description": "3"},
                    {"url": "https://example.com/album/?p=-1", "description": "1"},
                    {"url": "https://example.com/album/?p=next", "description": "next"},
                    {"url": "https://example.com/album/?page=3&p=4", "description": "3"},
                    {"url": "https://example.com/album/pg3.jpg", "description": "3"},
                    {"url": "https://example.com/album/pg3.html", "description": "別の記事"},
                ]
                self.assertEqual(pagination.pagination_urls(self.engine, {"links": links}, root), [])

    def test_labeled_page_numbers_and_rel_next_are_supported(self):
        for description, rel in [("第3頁", ""), ("3ページ", ""), ("Page 3", ""), ("3 / 20", ""), ("３", ""), ("", "next")]:
            with self.subTest(description=description, rel=rel):
                data = {"links": [{"url": "pg3.html", "description": description, "rel": rel}]}
                self.assertEqual(pagination.pagination_urls(self.engine, data, "https://example.com/album/pg2.html"),
                                 ["https://example.com/album/pg3.html"])

    def test_both_modes_use_navigation_but_keep_their_original_image_rules(self):
        for mode in ["person", "general"]:
            with self.subTest(mode=mode):
                engine = bridge.load_engine()
                original = engine.person_name_evidence
                original_expand = engine.expanded_candidates
                bridge.Bridge(engine, mode).install()
                self.assertIsNot(engine.expanded_candidates, original_expand)
                if mode == "person":
                    self.assertIs(engine.person_name_evidence, original)
                else:
                    self.assertTrue(engine.person_presence(None, None)["detected"])

    def test_article_ids_and_plain_next_links_need_pagination_evidence(self):
        for root, other in [
            ("https://example.com/album-2024.html", "https://example.com/album-2025.html"),
            ("https://example.com/albums/101/", "https://example.com/albums/102/"),
            ("https://example.com/?p=101&id=person", "https://example.com/?p=102&id=person"),
        ]:
            for description, rel in [("次へ", "next"), ("102", ""), ("2025", "")]:
                with self.subTest(root=root, description=description):
                    data = {"links": [{"url": other, "description": description, "rel": rel}]}
                    self.assertEqual(pagination.pagination_urls(self.engine, data, root), [])
                    data["links"][0]["pagination"] = True
                    self.assertEqual(pagination.pagination_urls(self.engine, data, root), [])

    def test_displayed_page_one_preserves_numeric_article_id(self):
        root = "https://example.com/album-2024.html"
        other = "https://example.com/album-2025.html"
        data = {"pagination_current": 1, "links": [{"url": other, "description": "2025", "pagination": True}]}
        self.assertEqual(pagination.article_identity(self.engine, data, root), (root, 1))
        self.assertEqual(pagination.pagination_urls(self.engine, data, root), [])

    def test_title_years_editions_and_shared_headings_are_not_erased(self):
        cases = [
            ({"title": "人物名 写真集（2024）"}, {"title": "人物名 写真集（2025）"}, 2024, 2025),
            ({"title": "人物名 写真集 101"}, {"title": "人物名 写真集 102"}, 101, 102),
            ({"title": "人物名 写真集A", "headings": ["写真集"]}, {"title": "人物名 写真集B", "headings": ["写真集"]}, 1, 2),
            ({"title": "共通サイト名", "headings": ["人物名 写真集（1）"]}, {"title": "共通サイト名", "headings": ["人物名 写真集（2）"]}, 1, 2),
            ({"title": "人物名 写真集（7）"}, {"title": "人物名 写真集（8）"}, 1, 2),
            ({"title": "人物名 写真集（1）"}, {"title": "人物名 写真集（2）"}, 1, 2),
            ({"title": "Page 1"}, {"title": "Page 2"}, 1, 2),
        ]
        for first, second, first_position, second_position in cases:
            with self.subTest(first=first, second=second):
                self.assertFalse(pagination.same_article_titles(self.engine, first, second, first_position, second_position))
        for value in [1234, 1850, 2024, 2234]:
            self.assertFalse(pagination.same_article_titles(self.engine,
                {"title": f"人物名 写真集（{value}）", "pagination_current": value},
                {"title": f"人物名 写真集（{value+1}）", "pagination_current": value+1}, value, value+1))
        # A fixed volume number must stay fixed while explicit page counters change.
        self.assertTrue(pagination.same_article_titles(self.engine,
            {"title": "人物名 写真集(2) - サイト 第2頁", "headings": ["人物名 写真集"]},
            {"title": "人物名 写真集(2) - サイト 第3頁", "headings": ["人物名 写真集"]}, 2, 3))
        self.assertTrue(pagination.same_article_titles(self.engine,
            {"title": "人物名 写真集(1)", "pagination_current": 1},
            {"title": "人物名 写真集(2)", "pagination_current": 2}, 1, 2))
        self.assertTrue(pagination.same_article_titles(self.engine,
            {"title": "人物名 写真集(2) 第2頁", "headings": ["人物名 写真集(2)"], "pagination_current": 2},
            {"title": "人物名 写真集(2) 第3頁", "headings": ["人物名 写真集(3)"], "pagination_current": 3}, 2, 3))

    def test_mismatched_titles_do_not_continue_or_yield_other_album(self):
        with patch.object(self, "url", side_effect=lambda n: f"https://example.com/album-{2022+n}.html"):
            for n in [2, 3, 4]:
                links = [{"url": self.url(n + 1), "description": str(2023+n), "pagination": True}] if n < 4 else []
                self.pages[self.url(n)] = self.metadata(n, links, title=f"人物名 写真集（{2022+n}）")
                self.pages[self.url(n)]["pagination_current"] = 2022 + n
            results = self.expand()
            self.assertEqual(self.loaded, [self.url(2), self.url(3)])
            self.assertFalse(any(r["image_url"].endswith("photo-3.webp") for r in results))
            self.assertNotIn(self.url(4), self.loaded)

    def test_other_album_next_chain_stays_bounded_as_related_articles(self):
        for n in [2, 3, 4]:
            links = [{"url": self.url(n + 1), "description": "次へ", "rel": "next"}] if n < 4 else []
            self.pages[self.url(n)] = self.metadata(n, links)
        self.expand()
        # One related article is still allowed by the existing feature; its next
        # article must not turn into unlimited pagination of the first gallery.
        self.assertEqual(self.loaded, [self.url(2), self.url(3)])

    def test_first_article_number_one_is_not_an_automatic_page_link(self):
        data = {"links": [{"url": self.url(1), "description": "人物名の別写真集"}]}
        self.assertEqual(pagination.pagination_urls(self.engine, data, self.url(2)), [])

    def continuation_gallery(self, style):
        scenes = ["表紙", "桜の下", "菜の花畑", "川のほとり", "夕暮れ"]
        for n in range(1, 6):
            neighbors = {i for i in [n - 1, n + 1, 5] if 1 <= i <= 5 and i != n}
            data = self.metadata(n, [self.link(i) for i in sorted(neighbors)], title="人物名の春の桜撮影写真集")
            data.pop("pagination_current")
            if style == "ratio":
                data["title"] = f"人物名の春の桜撮影写真集 ({n}/5)"
            elif style == "subtitle":
                data["title"] = f"人物名の春の桜撮影写真集 - {scenes[n-1]}"
            elif style == "combined":
                data["title"] = f"人物名の春の桜撮影写真集 - {scenes[n-1]} ({n}/5)"
            self.pages[self.url(n)] = data

    def test_unselected_pager_ratio_and_subtitles_reach_the_last_page(self):
        for style in ["counter", "ratio", "subtitle", "combined"]:
            with self.subTest(style=style):
                self.pages = {}; self.loaded = []; self.visited = set(); self.seen = set()
                self.continuation_gallery(style)
                results = self.expand()
                self.assertEqual(self.loaded, [self.url(n) for n in [2, 1, 3, 4, 5]])
                self.assertEqual({r["image_url"] for r in results}, {f"https://images.example.com/album/photo-{n}.webp" for n in range(1, 6)})

    def test_p_query_without_selected_page_uses_shared_declared_article(self):
        with patch.object(self, "url", side_effect=lambda n: f"https://example.com/album/?p={n}"):
            self.continuation_gallery("counter")
            for data in self.pages.values():
                data["article_urls"] = ["https://example.com/albums/77/"]
            results = self.expand()
            self.assertEqual(self.loaded, [self.url(n) for n in [2, 1, 3, 4, 5]])
            self.assertTrue(any(r["image_url"].endswith("photo-5.webp") for r in results))

    def test_one_way_pager_can_use_an_exact_declared_article_id(self):
        self.continuation_gallery("counter")
        for n, data in enumerate(self.pages.values(), 1):
            data["article_urls"] = ["https://example.com/albums/77/"]
            data["links"] = [self.link(n + 1)] if n < 5 else []
        self.expand()
        self.assertEqual(self.loaded, [self.url(n) for n in [2, 3, 4, 5]])

    def test_rejected_continuation_can_later_start_its_own_gallery(self):
        self.pages[self.url(2)] = self.metadata(2, [self.link(3)], title="人物名の写真集A")
        self.pages[self.url(3)] = self.metadata(3, [self.link(2), self.link(4)], title="人物名の写真集B")
        self.pages[self.url(4)] = self.metadata(4, [self.link(3)], title="人物名の写真集B")
        for data in self.pages.values(): data.pop("pagination_current")
        seeds = [{"page_url": self.url(n), "image_url": f"https://images.example.com/album/photo-{n}.webp"} for n in [2, 3]]
        def load(page, url, cache):
            self.loaded.append(url)
            return {"final_url": url, "metadata": self.pages[url]}
        with patch.object(self.engine, "load_source_page", side_effect=load):
            results = list(self.engine.expanded_candidates(iter(seeds), object(), self.options, self.seen, self.visited, {}, self.discovery))
        self.assertEqual(self.loaded, [self.url(n) for n in [2, 3, 4]])
        additional = [r for r in results if r.get("discovery") == "sibling_page"]
        self.assertEqual([r["image_url"] for r in additional], ["https://images.example.com/album/photo-4.webp"])

    def other_url(self, n):
        return f"https://example.com/beauty/other-gallery{'-' + str(n) if n != 1 else ''}.html"

    def run_seeds(self, urls):
        seeds = [{"page_url": url, "image_url": f"https://images.example.com/seed-{i}.webp"} for i, url in enumerate(urls)]
        def load(page, url, cache):
            self.loaded.append(url)
            value = self.pages[url]
            return value if "final_url" in value else {"final_url": url, "metadata": value}
        with patch.object(self.engine, "load_source_page", side_effect=load):
            return list(self.engine.expanded_candidates(iter(seeds), object(), self.options, self.seen, self.visited, {}, self.discovery))

    def linear_gallery(self, last):
        for n in range(1, last + 1):
            self.pages[self.url(n)] = self.metadata(n, [self.link(i) for i in [n - 1, n + 1] if 1 <= i <= last])

    def test_related_gallery_reads_one_page_until_it_is_an_independent_result(self):
        self.pages[self.url(2)] = self.metadata(2, [{"url": self.other_url(1), "description": "人物名の別写真集"}])
        for n in [1, 2, 3]:
            links = [{"url": self.other_url(i), "description": str(i), "pagination": True} for i in [n - 1, n + 1] if 1 <= i <= 3]
            data = self.metadata(n, links, title="人物名の別写真集")
            data["images"] = [{"urls": [f"https://images.example.com/other/{n}-{k}.webp"], "description": "人物名の写真", "content": True} for k in "ab"]
            self.pages[self.other_url(n)] = data
        self.options.page_images = 1
        # As a related article only its first page is read.
        self.run_seeds([self.url(2)])
        self.assertEqual(self.loaded, [self.url(2), self.other_url(1)])
        # Found later as its own search result, the same gallery is followed to the end
        # without re-reading or exceeding the per-page limit of its first page.
        self.loaded, self.visited, self.seen = [], set(), set()
        results = self.run_seeds([self.url(2), self.other_url(1)])
        self.assertEqual(self.loaded, [self.url(2), self.other_url(1), self.other_url(2), self.other_url(3)])
        additional = [r["image_url"] for r in results if r["discovery"] != "search"]
        self.assertEqual(additional, ["https://images.example.com/album/photo-2.webp"] +
                         [f"https://images.example.com/other/{n}-a.webp" for n in [1, 2, 3]])

    def test_related_gallery_pages_follow_the_setting(self):
        self.pages[self.url(2)] = self.metadata(2, [{"url": self.other_url(1), "description": "人物名の別写真集"}])
        for n in range(1, 6):
            links = [{"url": self.other_url(i), "description": str(i), "pagination": True} for i in [n - 1, n + 1] if 1 <= i <= 5]
            data = self.metadata(n, links, title="人物名の別写真集")
            data["images"] = [{"urls": [f"https://images.example.com/other/{n}.webp"], "description": "人物名の写真", "content": True}]
            self.pages[self.other_url(n)] = data
        for setting, read in [(1, 1), (3, 3), (-1, 5)]:
            with self.subTest(setting=setting):
                self.loaded, self.visited, self.seen = [], set(), set()
                pagination.install(self.engine, setting)
                results = self.run_seeds([self.url(2)])
                self.assertEqual(self.loaded, [self.url(2)] + [self.other_url(n) for n in range(1, read + 1)])
                self.assertEqual([r["image_url"] for r in results if r["discovery"] == "sibling_page"],
                                 [f"https://images.example.com/other/{n}.webp" for n in range(1, read + 1)])
        # Cut short as a related article, the gallery continues once it is a search result of its own.
        self.loaded, self.visited, self.seen = [], set(), set()
        pagination.install(self.engine, 3)
        results = self.run_seeds([self.url(2), self.other_url(1)])
        self.assertEqual(self.loaded, [self.url(2)] + [self.other_url(n) for n in range(1, 6)])
        found = [r["image_url"] for r in results if r["discovery"] != "search"]
        self.assertEqual(found, ["https://images.example.com/album/photo-2.webp"] +
                         [f"https://images.example.com/other/{n}.webp" for n in range(1, 6)])

    def related_gallery(self, last, empty=()):
        # Next-page links only, so a resumed walk cannot first spend its budget on pages already read.
        self.pages[self.url(2)] = self.metadata(2, [{"url": self.other_url(1), "description": "人物名の別写真集"}])
        for n in range(1, last + 1):
            links = [{"url": self.other_url(n + 1), "description": str(n + 1), "pagination": True}] if n < last else []
            data = self.metadata(n, links, title="人物名の別写真集")
            data["images"] = [] if n in empty else [{"urls": [f"https://images.example.com/other/{n}.webp"], "description": "人物名の写真", "content": True}]
            self.pages[self.other_url(n)] = data

    def test_gallery_stopped_by_the_safety_limit_is_not_resumed_in_the_same_search(self):
        self.related_gallery(5)
        pagination.install(self.engine, -1)
        with patch.object(pagination, "ALBUM_PAGE_LIMIT", 3), patch("builtins.print"):
            self.run_seeds([self.url(2), self.other_url(3)])
        self.assertEqual(self.loaded, [self.url(2)] + [self.other_url(n) for n in [1, 2, 3]])

    def test_gallery_stopped_by_empty_pages_is_not_resumed_in_the_same_search(self):
        self.related_gallery(8, empty=range(2, 7))
        pagination.install(self.engine, -1)
        with patch("builtins.print"):
            self.run_seeds([self.url(2), self.other_url(6)])
        self.assertEqual(self.loaded, [self.url(2)] + [self.other_url(n) for n in range(1, 7)])

    def test_a_new_start_page_counts_toward_the_safety_limit(self):
        self.related_gallery(6)
        with patch.object(pagination, "ALBUM_PAGE_LIMIT", 3), patch("builtins.print"):
            self.run_seeds([self.url(2), self.other_url(2)])
        # other-1 as a related page, other-2 as a new search result, then one more page.
        self.assertEqual(self.loaded, [self.url(2)] + [self.other_url(n) for n in [1, 2, 3]])

    def test_a_stop_by_one_search_engine_also_stops_the_other(self):
        self.linear_gallery(12)
        for n in range(3, 8):
            self.pages[self.url(n)]["images"] = []
        cache = {}
        def walk(start):
            seed = {"page_url": self.url(start), "image_url": f"https://images.example.com/seed-{start}.webp"}
            return self.engine.expanded_candidates(iter([seed]), object(), self.options, self.seen, self.visited, cache, self.discovery)
        def load(page, url, cache):
            self.loaded.append(url)
            return {"final_url": url, "metadata": self.pages[url]}
        with patch.object(self.engine, "load_source_page", side_effect=load), patch("builtins.print"):
            duckduckgo, google = walk(10), walk(2)
            for _ in range(3):
                next(duckduckgo)  # pages 10 and 9 are read; page 11 is still queued
            list(google)          # pages 3-7 have no candidates: the gallery stops
            list(duckduckgo)
        self.assertEqual(self.loaded, [self.url(n) for n in [10, 9, 2, 1, 3, 4, 5, 6, 7]])

    def test_only_real_fetches_are_counted(self):
        # Page 3 is queued, then read by the other search engine's walk. Skipping it here
        # costs nothing, so page 5 is still within 4 loads.
        self.linear_gallery(8)
        self.pages[self.url(2)]["links"].append(self.link(4))
        def load(page, url, cache):
            self.loaded.append(url)
            if url == self.url(1):
                self.visited.add(self.url(3))
            return {"final_url": url, "metadata": self.pages[url]}
        seed = {"page_url": self.url(2), "image_url": "https://images.example.com/seed.webp"}
        with patch.object(self.engine, "load_source_page", side_effect=load), \
                patch.object(pagination, "ALBUM_PAGE_LIMIT", 4), patch("builtins.print"):
            list(self.engine.expanded_candidates(iter([seed]), object(), self.options, self.seen, self.visited, {}, self.discovery))
        self.assertEqual(self.loaded, [self.url(n) for n in [2, 1, 4, 5]])

    def test_a_redirect_to_a_page_already_read_is_counted(self):
        self.linear_gallery(5)
        alias = "https://example.com/beauty/latest.html"
        self.pages[alias] = {"final_url": self.url(3), "metadata": self.pages[self.url(3)]}
        cache = {}
        def load(page, url, cache):
            self.loaded.append(url)
            value = self.pages[url]
            return value if "final_url" in value else {"final_url": url, "metadata": value}
        seeds = [{"page_url": url, "image_url": f"https://images.example.com/seed-{i}.webp"} for i, url in enumerate([self.url(2), alias])]
        with patch.object(self.engine, "load_source_page", side_effect=load):
            list(self.engine.expanded_candidates(iter(seeds), object(), self.options, self.seen, self.visited, cache, self.discovery))
        self.assertEqual(self.loaded, [self.url(n) for n in [2, 1, 3, 4, 5]] + [alias])
        self.assertEqual(cache["_pagination_loads"], {self.url(1): 6})

    def test_empty_pages_are_counted_across_a_resumed_walk(self):
        self.related_gallery(9, empty=range(1, 9))
        pagination.install(self.engine, 3)
        with patch("builtins.print"):
            self.run_seeds([self.url(2), self.other_url(3)])
        # Three empty pages as a related article, two more after resuming: five in all.
        self.assertEqual(self.loaded, [self.url(2)] + [self.other_url(n) for n in range(1, 6)])

    def test_safety_limit_counts_failed_and_rejected_loads(self):
        self.linear_gallery(8)
        self.pages[self.url(2)]["links"].append(self.link(4))
        self.pages[self.url(1)] = self.metadata(1, [self.link(2)], title="人物名の別の記事")
        self.pages[self.url(3)] = ValueError("HTTP 404")
        with patch.object(pagination, "ALBUM_PAGE_LIMIT", 4), patch("builtins.print"):
            self.expand()
        self.assertEqual(self.loaded, [self.url(n) for n in [2, 1, 3, 4]])

    def test_related_pages_option_is_validated_and_passed(self):
        with patch.object(bridge, "Bridge") as adapter, patch.object(bridge, "load_engine"):
            adapter.return_value.install.side_effect = RuntimeError("stop")
            for argv, expected in [([], 1), (["--related-pages", "-1"], -1), (["--related-pages", "10"], 10)]:
                with self.subTest(argv=argv), self.assertRaises(RuntimeError):
                    bridge.main(["人物名", *argv])
                self.assertEqual(adapter.call_args.kwargs["related_pages"], expected)
            for value in ["0", "-2"]:
                with self.subTest(value=value), self.assertRaises(SystemExit), patch("sys.stderr"):
                    bridge.main(["人物名", "--related-pages", value])

    def test_listing_page_classification(self):
        for url, expected in [
            ("https://example.com/tag/kyoto-autumn/?page=3", True),
            ("https://example.com/tag/kyoto-autumn/page/3/", True),
            ("https://example.com/category/travel/", True),
            ("https://example.com/archive/2024/12/", True),
            ("https://example.com/archive/2024/12/?page=2", True),
            ("https://example.com/archive/2024/12/page/2/", True),
            ("https://example.com/archives/2024/?paged=3", True),
            ("https://example.com/authors/someone/pg2.html", True),
            ("https://example.com/?s=%E4%BA%BA%E7%89%A9&paged=2", True),
            ("https://example.com/search.php?q=name&page=2", True),
            ("https://example.com/category/travel/kyoto-album/", False),
            ("https://example.com/archive/2024/gallery-123/page/2/", False),
            ("https://example.com/beauty/album-2026-2.html", False),
            ("https://example.com/album.html?id=5&tag=spring&page=2", False),
            ("https://example.com/album/?s=&p=2", False),
            ("https://example.com/tagged-photos/album-3.html", False),
        ]:
            with self.subTest(url=url):
                self.assertIs(pagination.listing_page(url), expected)

    def test_listing_pages_keep_their_images_but_are_not_paginated(self):
        with patch.object(self, "url", side_effect=lambda n: f"https://example.com/tag/kyoto-autumn/?page={n}"):
            self.linear_gallery(5)
            results = self.expand()
        self.assertEqual(self.loaded, ["https://example.com/tag/kyoto-autumn/?page=2"])
        self.assertTrue(any(r["discovery"] == "same_page" for r in results))

    def test_dated_archive_is_a_listing_in_every_page_form(self):
        for form in ["https://example.com/archive/2024/12/?page={}", "https://example.com/archive/2024/12/page/{}/"]:
            with self.subTest(form=form):
                self.pages, self.loaded, self.visited, self.seen = {}, [], set(), set()
                with patch.object(self, "url", side_effect=lambda n: form.format(n) if n != 1 else "https://example.com/archive/2024/12/"):
                    self.linear_gallery(5)
                    with patch("builtins.print") as log:
                        self.expand()
                    self.assertEqual(self.loaded, [form.format(2)])
                    self.assertIn("一覧ページ", log.call_args_list[-1].args[0])

    def test_known_images_never_stop_pagination(self):
        self.linear_gallery(8)
        self.seen.update(f"https://images.example.com/album/photo-{n}.webp" for n in range(1, 8))
        results = self.expand()
        self.assertIn(self.url(8), self.loaded)
        self.assertTrue(any(r["image_url"].endswith("photo-8.webp") for r in results))

    def test_five_pages_without_any_candidate_stop_pagination(self):
        self.linear_gallery(8)
        for n in range(3, 8):
            self.pages[self.url(n)]["images"] = []
        with patch("builtins.print") as log:
            self.expand()
        self.assertEqual(self.loaded, [self.url(n) for n in [2, 1, 3, 4, 5, 6, 7]])
        self.assertIn("画像のないページが5件", log.call_args_list[-1].args[0])

    def test_four_empty_pages_then_a_candidate_continue(self):
        self.linear_gallery(8)
        for n in range(3, 7):
            self.pages[self.url(n)]["images"] = []
        self.expand()
        self.assertIn(self.url(8), self.loaded)

    def test_safety_limit_counts_every_page_load(self):
        self.linear_gallery(8)
        with patch.object(pagination, "ALBUM_PAGE_LIMIT", 4), patch("builtins.print") as log:
            results = self.expand()
        self.assertEqual(self.loaded, [self.url(n) for n in [2, 1, 3, 4]])
        self.assertFalse(any(r["image_url"].endswith("photo-5.webp") for r in results))
        self.assertIn("4ページに達した", log.call_args_list[-1].args[0])

    def test_unselected_pager_does_not_trust_one_way_article_links(self):
        self.pages[self.url(2)] = self.metadata(2, [self.link(3)])
        self.pages[self.url(3)] = self.metadata(3)
        for data in self.pages.values(): data.pop("pagination_current")
        results = self.expand()
        self.assertEqual(self.loaded, [self.url(2), self.url(3)])
        self.assertFalse(any(r["image_url"].endswith("photo-3.webp") for r in results))

    def test_relaxed_continuations_keep_different_albums_and_ids_out(self):
        for reason in ["year", "generic_heading", "declared_id", "total", "volume"]:
            with self.subTest(reason=reason):
                self.pages = {}; self.loaded = []; self.visited = set(); self.seen = set()
                first = self.metadata(2, [self.link(3)])
                second = self.metadata(3, [self.link(2), self.link(4)])
                first.pop("pagination_current"); second.pop("pagination_current")
                if reason == "year":
                    first["title"], second["title"] = "人物名の写真集 - 2024", "人物名の写真集 - 2025"
                elif reason == "generic_heading":
                    first["title"], second["title"] = "人物名 写真集A", "人物名 写真集B"
                    first["headings"] = second["headings"] = ["写真集"]
                elif reason == "declared_id":
                    first["title"], second["title"] = "人物名の写真集 - 桜", "人物名の写真集 - 菜の花"
                    first["article_urls"] = ["https://example.com/albums/77/"]
                    second["article_urls"] = ["https://example.com/albums/88/"]
                elif reason == "total":
                    first["title"], second["title"] = "人物名の写真集 (2/36)", "人物名の写真集 (3/40)"
                else:
                    first["title"], second["title"] = "人物名の写真集（2024）", "人物名の写真集（2025）"
                self.pages[self.url(2)], self.pages[self.url(3)] = first, second
                results = self.expand()
                self.assertEqual(self.loaded, [self.url(2), self.url(3)])
                self.assertFalse(any(r["image_url"].endswith("photo-3.webp") for r in results))

    def test_generic_namespace_does_not_make_album_editions_into_pages(self):
        with patch.object(self, "url", side_effect=lambda n: f"https://example.com/albums/{n}/"):
            self.pages[self.url(2)] = self.metadata(2, [self.link(3)])
            self.pages[self.url(3)] = self.metadata(3, [self.link(2), self.link(4)])
            for data in self.pages.values():
                data.pop("pagination_current")
                data["headings"] = ["人物名の写真集"]
            results = self.expand()
            self.assertFalse(any(r["image_url"].endswith("photo-3.webp") for r in results))

    def test_generic_query_can_use_an_identical_distinctive_article_heading(self):
        with patch.object(self, "url", side_effect=lambda n: f"https://example.com/album/?p={n}"):
            self.continuation_gallery("counter")
            for data in self.pages.values(): data["title"] = data["headings"][0]
            self.expand()
            self.assertEqual(self.loaded, [self.url(n) for n in [2, 1, 3, 4, 5]])

    def test_site_name_or_missing_article_heading_does_not_prove_a_gallery(self):
        for heading in [[], ["共通サイト名"]]:
            with self.subTest(heading=heading), patch.object(self, "url", side_effect=lambda n: f"https://example.com/albums/{n}/"):
                self.pages = {}; self.loaded = []; self.visited = set(); self.seen = set()
                for n in [2, 3]:
                    data = self.metadata(n, [self.link(5 - n)])
                    data.pop("pagination_current")
                    data.update(title="共通サイト名", headings=heading, site_names=["共通サイト名"])
                    self.pages[self.url(n)] = data
                results = self.expand()
                self.assertFalse(any(r["image_url"].endswith("photo-3.webp") for r in results))

    def test_ratio_must_match_page_positions_and_keep_total(self):
        self.assertTrue(pagination.same_article_titles(self.engine,
            {"title": "人物名の写真集 (2/36)"}, {"title": "人物名の写真集 (3/36)"}, 2, 3))
        for second, a, b in [("人物名の写真集 (3/40)", 2, 3), ("人物名の写真集 (3/36)", 20, 30)]:
            self.assertFalse(pagination.same_article_titles(self.engine,
                {"title": "人物名の写真集 (2/36)"}, {"title": second}, a, b))
        self.assertTrue(pagination.same_article_titles(self.engine,
            {"title": "人物名の写真集 (2/36)", "headings": ["人物名の写真集 (2/36)"]},
            {"title": "人物名の写真集 (2/36)", "headings": ["人物名の写真集 (2/36)"]}, 2, 3))


@unittest.skipUnless(Path("/Applications/Google Chrome.app").exists(), "installed Chrome")
class PaginationBrowserTests(unittest.TestCase):
    def test_real_dom_unselected_pagers_and_variable_titles_keep_album_boundaries(self):
        import io
        from urllib.parse import urlsplit
        from PIL import Image
        from playwright.sync_api import sync_playwright
        image = io.BytesIO(); Image.new("RGB", (600, 800), "green").save(image, format="PNG")
        host = "https://gallery-fixture.test"
        styles = ["counter", "ratio", "subtitle", "combined", "wordpress", "query", "year", "canonical_conflict", "generic_heading", "one_way"]
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            try:
                for style in styles:
                    with self.subTest(style=style):
                        engine = bridge.load_engine(); bridge.Bridge(engine).install()
                        def url(n):
                            if style == "query": return host + f"/album/?p={n}"
                            return host + "/gallery/cherry-trip" + (f"-{n}" if n != 1 else "") + ".html"
                        pages = {engine.canonical_page_url(url(n)): n for n in range(1, 6)}
                        requested = []
                        def route_request(route):
                            parsed = urlsplit(route.request.url)
                            if parsed.path.startswith('/images/'):
                                route.fulfill(content_type="image/png", body=image.getvalue()); return
                            n = pages.get(engine.canonical_page_url(route.request.url))
                            if n is None: route.abort(); return
                            requested.append(n)
                            neighbors = [n + 1] if style == "one_way" else sorted({n - 1, n + 1, 5} - {n})
                            links = ''.join(f'<li><a class="page-numbers" href="{url(i)}">{i}</a></li>' for i in neighbors if 1 <= i <= 5)
                            heading = '人物名の春の桜撮影写真集'
                            title = f'{heading} ({n})'
                            if style == "ratio": title = f'{heading} ({n}/5)'
                            if style in {"subtitle", "combined", "canonical_conflict"}:
                                title = heading + ' - ' + ['表紙', '桜の下', '菜の花畑', '川辺', '夕暮れ'][n-1]
                            if style == "combined": title += f' ({n}/5)'
                            if style == "year": title = f'{heading} ({2022+n})'
                            if style == "generic_heading":
                                title = '人物名の写真集A' if n == 2 else '人物名の写真集B'; heading = '写真集'
                            canonical = ''
                            if style in {"query", "canonical_conflict"}:
                                article_id = 77 if style == "query" or n == 2 else 88
                                canonical = f'<link rel="canonical" href="/albums/{article_id}/">'
                            container = 'page-numbers' if style == "wordpress" else 'paging'
                            body = f'<title>{title}</title>{canonical}<main><h1>{heading}</h1><img alt="人物名" src="/images/{n}.png"><ul class="{container}">{links}</ul></main>'
                            route.fulfill(content_type="text/html; charset=utf-8", body=body)
                        context = browser.new_context()
                        try:
                            context.route('**/*', route_request)
                            page = context.new_page(); cache = {}
                            seed = {"page_url": url(2), "image_url": host + '/images/2.png'}
                            options = SimpleNamespace(name="人物名", page_images=30, sibling_pages=1)
                            with patch.object(pagination.time, 'sleep'):
                                results = list(engine.expanded_candidates(iter([seed]), page, options, {seed['image_url']}, set(), cache, {"additional_candidates": 0, "errors": []}))
                            for entry in cache.values():
                                if 'metadata' in entry: self.assertNotIn('pagination_current', entry['metadata'])
                            if style in styles[:6]:
                                self.assertEqual(requested, [2, 1, 3, 4, 5])
                                self.assertEqual({r['image_url'] for r in results}, {host + f'/images/{n}.png' for n in range(1, 6)})
                            else:
                                self.assertEqual({r['image_url'] for r in results}, {seed['image_url']})
                                self.assertNotIn(4, requested)
                        finally:
                            context.close()
            finally:
                browser.close()

    def test_dom_distinguishes_post_navigation_and_current_page_from_article_id(self):
        from playwright.sync_api import sync_playwright
        engine = bridge.load_engine()
        bridge.Bridge(engine).install()
        root = "https://gallery-fixture.test/albums/album-2024.html"
        body = '''<title>人物名 写真集（2024）</title><main>
          <nav class="post-navigation"><a href="album-2025.html" rel="next">次へ</a></nav>
          <div class="pages"><span>1</span><a href="album-2024-2.html">2</a><a href="album-2024-3.html">3</a></div>
        </main>'''
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            try:
                context = browser.new_context()
                context.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=body))
                page = context.new_page()
                page.goto(root)
                metadata = engine.read_source_metadata(page)
            finally:
                browser.close()
        self.assertEqual(metadata["pagination_current"], 1)
        self.assertFalse(metadata["links"][0].get("pagination", False))
        self.assertTrue(metadata["links"][1]["pagination"])
        self.assertEqual(pagination.pagination_urls(engine, metadata, root),
                         [root.replace('.html', '-2.html'), root.replace('.html', '-3.html')])

    def test_real_dom_follows_other_formats_and_relative_next_links(self):
        import io
        from urllib.parse import urlsplit
        from PIL import Image
        from playwright.sync_api import sync_playwright
        host = "https://gallery-fixture.test"
        formats = [
            lambda n: host + ("/album/" if n == 1 else f"/album/pg{n}.html"),
            lambda n: host + ("/album/index.html" if n == 1 else f"/album/index_{n}.html"),
            lambda n: host + ("/album/" if n == 1 else f"/album/page/{n}/"),
            lambda n: host + ("/album/" if n == 1 else f"/album/{n}/"),
            lambda n: host + f"/album/?id=kept&p={n}",
            lambda n: host + f"/album/?id=kept&offset={(n - 1) * 20}",
        ]
        image = io.BytesIO()
        Image.new("RGB", (600, 800), "green").save(image, format="PNG")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            try:
                for make_url in formats:
                    engine = bridge.load_engine()
                    bridge.Bridge(engine).install()
                    pages = {engine.canonical_page_url(make_url(n)): n for n in range(1, 7)}
                    requested = []
                    def route_request(route):
                        url = engine.canonical_page_url(route.request.url)
                        if urlsplit(url).path.startswith("/images/"):
                            route.fulfill(content_type="image/png", body=image.getvalue())
                            return
                        n = pages.get(url)
                        if n is None:
                            route.abort()
                            return
                        requested.append(n)
                        links = ''
                        for destination, rel in [(n - 1, "prev"), (n + 1, "next")]:
                            if 1 <= destination <= 6:
                                target = urlsplit(make_url(destination))
                                href = target.path + ("?" + target.query if target.query else "")
                                links += f'<a href="{href}" rel="{rel}">Page {destination}</a>'
                        route.fulfill(content_type="text/html; charset=utf-8", body=f'<title>人物名の写真集 Page {n}</title><main><h1>人物名の写真集</h1><img alt="人物名の写真" src="/images/{n}.png"><nav>{links}</nav></main>')
                    with self.subTest(url=make_url(2)):
                        context = browser.new_context()
                        try:
                            context.route("**/*", route_request)
                            page = context.new_page()
                            seed = {"page_url": make_url(2), "image_url": host + "/images/2.png", "title": "人物名"}
                            options = SimpleNamespace(name="人物名", page_images=30, sibling_pages=1)
                            discovery = {"additional_candidates": 0, "errors": []}
                            with patch.object(pagination.time, "sleep"):
                                results = list(engine.expanded_candidates(iter([seed]), page, options, {seed["image_url"]}, set(), {}, discovery))
                            self.assertEqual(requested, [2, 1, 3, 4, 5, 6])
                            self.assertEqual(len(results), 6)
                            self.assertEqual(discovery["errors"], [])
                        finally:
                            context.close()
            finally:
                browser.close()

    def test_real_dom_navigation_finds_36_pages_before_related_article(self):
        import io
        import re
        from urllib.parse import urlsplit
        from PIL import Image
        from playwright.sync_api import sync_playwright
        engine = bridge.load_engine()
        bridge.Bridge(engine).install()
        image = io.BytesIO()
        Image.new("RGB", (600, 800), "green").save(image, format="PNG")
        requested = []
        root = "https://gallery-fixture.test/beauty/album"
        def route_request(route):
            path = urlsplit(route.request.url).path
            if path.endswith(".png"):
                route.fulfill(content_type="image/png", body=image.getvalue())
                return
            if path.endswith("/related.html"):
                requested.append("related")
                route.fulfill(content_type="text/html; charset=utf-8", body='<title>人物名の別作品</title><main><img alt="人物名" src="/related.png"></main>')
                return
            match = re.fullmatch(r"/beauty/album(?:-(\d+))?\.html", path)
            if not match:
                route.abort()
                return
            number = int(match[1] or 1)
            requested.append(number)
            pages = {1, *range(3, 11), 36}
            if number < 36:
                pages.add(number + 1)
            if number > 1:
                pages.add(number - 1)
            links = ''.join(f'<a href="{root}{"-" + str(n) if n != 1 else ""}.html">{n}</a>' for n in sorted(pages) if n != number)
            route.fulfill(content_type="text/html; charset=utf-8", body=f'<title>人物名の写真集({number})</title><main><h1>人物名の写真集</h1><div class="pictures"><img alt="人物名の写真" src="/photo-{number}.png"></div><a href="/beauty/related.html">人物名の別作品</a><nav><span aria-current="page">{number}</span>{links}</nav></main>')
        options = SimpleNamespace(name="人物名", page_images=30, sibling_pages=1)
        seed = {"page_url": root + "-2.html", "image_url": "https://gallery-fixture.test/photo-2.png", "title": "人物名"}
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            try:
                context = browser.new_context()
                context.route("**/*", route_request)
                page = context.new_page()
                with patch.object(pagination.time, "sleep"):
                    results = list(engine.expanded_candidates(iter([seed]), page, options, {seed["image_url"]}, set(), {}, {"additional_candidates": 0, "errors": []}))
            finally:
                browser.close()
        self.assertEqual(requested, [2, 1, *range(3, 37), "related"])
        self.assertEqual(len(results), 37)  # seed + 35 page images + one related image
        self.assertTrue(any(r["image_url"].endswith("photo-36.png") for r in results))


if __name__ == "__main__":
    unittest.main()

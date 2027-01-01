#!/usr/bin/env python3
"""Validate published URL metadata, real internal targets and shared entities.

check_pages_runtime.py separately tests the URLs with Cloudflare's actual router.
Physical .html files are retained; public Pages URLs have no .html extension.
"""
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlsplit
import hashlib
import json
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1] / "dist"
ORIGIN = "https://www.silverback-network.com"
PUBLISHER = "https://wescaleit.com/#organization"
BRAND = "https://wescaleit.com/#brand-silverback"
AUTHOR = "https://wescaleit.com/florian-zegar#person"
PAGES = ["index.html", "interim-manager-tagessatz.html",
         "vermittlung-bei-silverback.html", "externe-it-experten.html",
         "it-management-auf-zeit.html", "sap-freelancer.html",
         "freelancer-softwareentwicklung.html"]
PAGES += [item["slug"] + ".html" for item in json.loads((ROOT / "content-clusters.json").read_text())]
INSIGHTS = json.loads((ROOT / "insights.json").read_text())
assert len(INSIGHTS) == 10 and len({x["slug"] for x in INSIGHTS}) == 10
PAGES += [x["slug"] + ".html" for x in INSIGHTS]
LEGAL = ["impressum.html", "datenschutz.html"]
OWNED_HOSTS = {"wescaleit.com", "www.wescaleit.com", "ciso2hero.com", "www.ciso2hero.com",
               "psoydo.com", "www.psoydo.com", "silverback-network.com", "www.silverback-network.com"}
ROUTES = {"/" if name == "index.html" else "/" + name.removesuffix(".html"): name
          for name in PAGES + LEGAL}
ANALYTICS_SRC = "analytics.js?v=" + hashlib.sha256((ROOT / "analytics.js").read_bytes()).hexdigest()[:12]


class Page(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.h1 = 0
        self.in_title = False
        self.title = ""
        self.meta = {}
        self.canonicals = []
        self.links = []
        self.images = []
        self.scripts = []
        self.ids = set()
        self.json_scripts = []
        self._json = None
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "h1":
            self.h1 += 1
        if tag == "title":
            self.in_title = True
        if tag == "meta":
            self.meta[attrs.get("name") or attrs.get("property")] = attrs.get("content", "")
        if tag == "link" and attrs.get("rel") == "canonical":
            self.canonicals.append(attrs.get("href", ""))
        if tag == "img":
            self.images.append(attrs)
        if tag == "a" and "href" in attrs:
            self.links.append(attrs["href"])
        if tag == "script" and "src" in attrs:
            self.scripts.append(attrs["src"])
        if "id" in attrs:
            self.ids.add(attrs["id"])
        if tag == "script" and attrs.get("type") == "application/ld+json":
            self._json = []

    def handle_data(self, text):
        if self.in_title:
            self.title += text
        if self._json is not None:
            self._json.append(text)

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag == "script" and self._json is not None:
            self.json_scripts.append(json.loads("".join(self._json)))
            self._json = None


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


pages = {route: Page((ROOT / filename).read_text(encoding="utf-8"))
         for route, filename in ROUTES.items()}
assert len({page.title for page in pages.values()}) == len(pages), "Duplicate page titles"
assert len({page.meta.get("description") for page in pages.values()}) == len(pages), "Duplicate meta descriptions"
# Editorial guardrail, not a promise about Google snippets or a pixel-based SEO score.
assert pages["/interim-manager-tagessatz"].title == "Interim Manager: Tagessätze & Kosten | Silverback Network"
assert pages["/vermittlung-bei-silverback"].title == "IT-Vermittlung: Ablauf & Konditionen | Silverback Network"
for route, page in pages.items():
    canonical = ORIGIN + route
    assert page.canonicals == [canonical], (route, "canonical", page.canonicals)
    assert page.meta.get("og:url") == canonical, (route, "og:url")
    assert page.h1 == 1 and page.title.strip() and page.meta.get("description"), (route, "page metadata")
    assert "noindex" not in page.meta.get("robots", "").lower(), (route, "noindex")
    analytics = [src for src in page.scripts if urlsplit(src).path.split("/")[-1] == "analytics.js"]
    assert [src.lstrip("/") for src in analytics] == [ANALYTICS_SRC], (route, "Refresh analytics.js content version on every page", analytics, ANALYTICS_SRC)

    for img in page.images:
        assert "alt" in img, (route, "Missing image alt attribute", img.get("src"))
        # Empty alt remains valid for decorative images; do not stuff keywords.
        src = urlsplit(img.get("src", ""))
        if not src.netloc and src.scheme not in ("data",):
            target = ROOT / unquote(urlsplit(urljoin(canonical, src.path)).path).lstrip("/")
            assert target.is_file(), (route, "Missing image resource", img.get("src"))

    for href in page.links:
        target = urlsplit(urljoin(canonical, href))
        if target.hostname in OWNED_HOSTS:
            assert not target.path.endswith(".html"), (route, "legacy public link", href)
        if target.netloc != urlsplit(ORIGIN).netloc or target.scheme not in ("http", "https"):
            continue
        path = unquote(target.path)
        if path in pages:
            if target.fragment:
                assert unquote(target.fragment) in pages[path].ids, (route, "missing anchor", href)
        else:
            assert (ROOT / path.lstrip("/")).is_file(), (route, "missing internal target", href)

    for value in strings(page.json_scripts):
        if value.startswith(ORIGIN + "/"):
            assert not urlsplit(value).path.endswith(".html"), (route, "legacy schema URL", value)
    if ROUTES[route] in LEGAL:
        continue
    nodes = [node for block in page.json_scripts for node in block.get("@graph", [block])]
    by_type = {node.get("@type"): node for node in nodes}
    assert by_type.get("Organization", {}).get("@id") == PUBLISHER, (route, "publisher identity")
    assert by_type.get("Brand", {}).get("@id") == BRAND, (route, "brand identity")
    assert by_type.get("WebSite", {}).get("publisher", {}).get("@id") == PUBLISHER, route
    for node in nodes:
        if node.get("@type") == "Service":
            assert node.get("provider", {}).get("@id") == PUBLISHER, route
            assert node.get("brand", {}).get("@id") == BRAND, route
        if node.get("@type") == "Article":
            assert node.get("url") == node.get("mainEntityOfPage") == canonical, route
            assert node.get("author", {}).get("@id") == AUTHOR, route
    if route in ("/externe-it-experten", "/it-management-auf-zeit"):
        assert by_type.get("Service", {}).get("url") == canonical, route
        assert not any(name and name.startswith("article:") for name in page.meta), "Service page has copied article metadata"

actual_urls = [entry.text for entry in ET.parse(ROOT / "sitemap.xml").getroot().findall(".//{*}loc")]
expected_urls = [ORIGIN + route for route in ROUTES]
assert sorted(actual_urls) == sorted(expected_urls), ("Sitemap does not match public routes", actual_urls)
assert len(actual_urls) == len(set(actual_urls)), "Duplicate sitemap entries"

home = (ROOT / "index.html").read_text(encoding="utf-8")
assert home.count('class="form-card form-card-unified"') == 1, "Exactly one form card is required"
assert home.count('data-form-id="LDDoxJ"') == 1, "Unified Tally form is missing or duplicated"
assert 'href="https://tally.so/r/LDDoxJ"' in home, "Direct form alternative missing"
assert 'data-form-id="pbgYgP"' not in home and 'data-form-id="yPO8Od"' not in home, "Legacy dual forms returned"
assert {"anfrage-formular", "projekt-formular", "experten-formular"} <= pages["/"].ids, "Existing anchors must remain compatible"
for route in list(pages)[1:]:
    assert not any(href in ("/#projekt-formular", "/#experten-formular") for href in pages[route].links), (route, "Use shared enquiry entry")

print(f"PASS: {len(pages)} extensionless public URLs, matching canonicals/OG/schema/sitemap, links/anchors and shared entities")
print("PASS: one shared published Tally form with both compatible legacy anchors")
print(f"PASS: all {len(pages)} pages reference the current analytics.js content hash")

print("PASS: unique titles/descriptions, focused article titles and image alt/resource checks")

# Keep the external-experts snippet concise and social metadata synchronized.
experts = pages["/externe-it-experten"]
assert experts.meta["description"] == "IT-Freelancer für SAP, Entwicklung und Projektmanagement finden. Silverback klärt Erfahrung, Verfügbarkeit und Kosten persönlich, mit offenen Konditionen."
assert experts.title == experts.meta["og:title"] == "IT-Freelancer finden | Externe Experten von Silverback"
experts_source = (ROOT / "externe-it-experten.html").read_text(encoding="utf-8")
assert "<h1>IT-Freelancer finden. Persönlich empfohlen.</h1>" in experts_source
assert "Was kostet die Vermittlung eines IT-Freelancers?" in experts_source
assert "üblicherweise 10 Euro netto je geleisteter Expertenstunde" in experts_source
assert experts.meta["description"] == experts.meta["og:description"]
# The hero illustration is decorative, not a content image or a link.
gorillas = [img for img in pages["/"].images if img.get("src") == "assets/silverback-gorilla-striped.png"]
assert len(gorillas) == 1 and gorillas[0].get("alt") == "", "Keep decorative gorilla silent for screen readers"
print("PASS: concise experts snippet and deliberately empty decorative-image alt")

assert "Der Ablauf unserer IT-Vermittlung beginnt mit einem Gespräch" in (ROOT / "vermittlung-bei-silverback.html").read_text(encoding="utf-8")


# The editorial contact guide is separate from the legal declarations.
# Snapshot matches the approved 2026-12-20 supervisory board / signatory update (6e38daf).
import re
imprint = (ROOT / "impressum.html").read_text(encoding="utf-8")
legal = imprint.split('<section class="legal-card">', 1)[1].split('<section aria-labelledby="orientierung">', 1)[0].strip()
assert hashlib.sha256(legal.encode()).hexdigest() == "e8f2c24e40ef294122c6750a0e59ac23d9f3363a7ba304d85ffe7f8373c0362d", "Legal declarations changed"
assert 'redaktionellen Wegweiser' in imprint
assert 'Ergänzend zu den Anbieterangaben im Impressum' in imprint
for target in ['/externe-it-experten', '/it-management-auf-zeit', '/vermittlung-bei-silverback', '/interim-manager-tagessatz', '/#anfrage-formular', '/datenschutz']:
    assert f'href="{target}"' in imprint, ('Contact guide target missing', target)
print("PASS: unchanged legal declarations and separately identified useful contact guide")

# Stable stylesheet names must carry their content version for returning visitors.
style_href = "styles.css?v=" + hashlib.sha256((ROOT / "styles.css").read_bytes()).hexdigest()[:12]
for html_name in PAGES + LEGAL:
    html_path = ROOT / html_name
    html_source = html_path.read_text(encoding="utf-8")
    assert (f'href="{style_href}"' in html_source or f'href="/{style_href}"' in html_source), (html_path.name, "Refresh stylesheet content version")
    assert 'href="styles.css"' not in html_source
print("PASS: every HTML page references current stylesheet content hash")

# Cloudflare's email helper is not site content. Keep this boundary narrow:
# no page, image transformation, challenge, or email decoder is excluded.
from urllib.robotparser import RobotFileParser
robots_source = (ROOT / "robots.txt").read_text(encoding="utf-8")
assert [line for line in robots_source.splitlines() if line.startswith("Disallow:")] == [
    "Disallow: /cdn-cgi/l/email-protection"
]
robot_rules = RobotFileParser()
robot_rules.parse(robots_source.splitlines())
for agent in ("Googlebot", "SeobilityBot", "*"):
    for route in ["/", "/impressum", "/datenschutz"] + ["/" + name.removesuffix(".html") for name in PAGES] + [
        "/styles.css", "/motion.js", "/assets/silverback-gorilla-striped.png",
        "/cdn-cgi/scripts/5c5dd728/cloudflare-static/email-decode.min.js",
        "/cdn-cgi/image/width=800/assets/test.png", "/cdn-cgi/challenge-platform/test"
    ]:
        assert robot_rules.can_fetch(agent, route), (agent, route)
    assert not robot_rules.can_fetch(agent, "/cdn-cgi/l/email-protection")
print("PASS: only Cloudflare email helper excluded; content and runtime assets allowed")

assert "Kontakt ohne eingebettetes Formular" in imprint
assert '<a href="/datenschutz#tally">' in imprint
assert "Gemeinsames Formular laden" in imprint and "Gemeinsames Formular laden" in (ROOT / "index.html").read_text(encoding="utf-8")

# Separate question-led Insights do not alter the 15 original topic clusters.
for item in INSIGHTS:
    route = "/" + item["slug"]
    page = pages[route]
    assert route in pages["/externe-it-experten"].links, ("Missing insight discovery link", route)
    assert "/" + item["service"] in page.links and item["source"] in page.links, route
    assert "/externe-it-experten#insights" in page.links, route
    assert any("#anfrage-formular" in href for href in page.links), route
    assert len(re.sub("<[^>]+>", " ", (ROOT / ROUTES[route]).read_text().split("<main",1)[1].split("</main>",1)[0]).split()) >= 250, route
print("PASS: 10 standalone question-led Insights with source, service, hub and enquiry links")

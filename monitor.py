import asyncio
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from playwright.async_api import BrowserContext, Page, async_playwright

# =============================================================================
# KONFIGURACJA I STAŁE
# =============================================================================

SEEN_FILE = Path("seen_offers.json")
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
NTFY_BASE_URL = "https://ntfy.sh"
WARSAW_TZ = timezone(timedelta(hours=1))  # grudzień = CET (UTC+1)

HP_OMEN_C1LP1EA_URL = (
    "https://www.hp.com/pl-pl/shop/products/laptops/"
    "laptop-gamingowy-hp-omen-max-16-ah0219nw-ultra-7-255hx-32gb-1tb-"
    "rtx5070ti-240hz-100-dci-p3-oled-2-5k-16-c1lp1ea-akd"
)

TRUSTED_DOMAINS: Dict[str, str] = {
    "x-kom.pl": "x-kom",
    "mediaexpert.pl": "Media Expert",
    "euro.com.pl": "RTV Euro AGD",
    "komputronik.pl": "Komputronik",
    "morele.net": "Morele",
    "mediamarkt.pl": "MediaMarkt",
    "neonet.pl": "Neonet",
    "delkom.pl": "Delkom",
    "avans.pl": "Avans",
    "hp.com": "HP Store",
    "elenovo.pl": "eLenovo",
    "lenovo.com": "Lenovo Store",
    "allegro.pl": "Allegro",
    "asus.com": "ASUS Store",
    "msi.com": "MSI Store",
    "acer.com": "Acer Store",
    "dell.com": "Dell Store",
    "gigabyte.com": "Gigabyte Store",
    "dreammachines.pl": "Dream Machines",
}

# Znane najniższe ceny z ostatnich 3 miesięcy (zasada 5)
KNOWN_3M_LOWS: Dict[str, Dict[str, object]] = {
    "DYHG5EECC4SD": {"price": 8999.0, "store": "Media Expert", "date": "01.10.2026"},
    "AA16-7802": {"price": 9345.99, "store": "Media Expert Outlet", "date": "04.12.2026"},
}

# Znane TGP dla konkretnych modeli / linii
KNOWN_TGP: Dict[str, Tuple[int, str]] = {
    "C1LP1EA": (140, "140 W"),
    "CB8Z3EA": (140, "140 W"),
    "DXHG4EECC4SD": (115, "115 W"),
    "DYHG5EECC4SD": (115, "115 W"),
    "AA16-7802": (175, "175 W"),
    "83LU0000PB": (140, "140 W"),
    "omen max": (140, "140–175 W"),
    "legion pro": (140, "140–175 W"),
    "alienware 16 area-51": (175, "175 W"),
    "a16 pro": (115, "115 W"),
}

# Wykluczone konkretne kody / modele (np. 16 GB RAM)
BLACKLISTED_MPNS = {"NH.QZWEP.001"}

# Wszystkie źródła do sprawdzenia w każdym przebiegu (Część A: outlety + Część B: nowe i Pepper)
OUTLET_URLS: List[Tuple[str, str]] = [
    ("Neonet", "https://www.neonet.pl/szukaj?q=OUTLET%20RTX"),
    ("Media Expert", "https://www.mediaexpert.pl/outlet?query=rtx+5070+ti"),
    ("Media Expert", "https://www.mediaexpert.pl/outlet?query=rtx+5080"),
    ("Media Expert", "https://www.mediaexpert.pl/outlet?query=rtx+5090"),
    ("Morele", "https://www.morele.net/wyszukiwarka/?q=outlet+rtx+5070+ti"),
    ("Morele", "https://www.morele.net/wyszukiwarka/?q=outlet+rtx+5080"),
    ("Morele", "https://www.morele.net/kategoria/laptopy-31/?q=DXHG4EECC4SD"),
    ("x-kom", "https://www.x-kom.pl/szukaj?q=outlet+rtx+5070+ti"),
    ("x-kom", "https://www.x-kom.pl/szukaj?q=outlet+rtx+5080"),
    ("x-kom", "https://www.x-kom.pl/goracy_strzal"),
    ("RTV Euro AGD", "https://www.euro.com.pl/outlet-laptopy-i-netbooki.bhtml"),
    ("RTV Euro AGD", "https://www.euro.com.pl/search/outlet.bhtml?keyword=rtx%205070%20ti"),
    ("RTV Euro AGD", "https://www.euro.com.pl/search/outlet.bhtml?keyword=rtx%205080"),
    ("MediaMarkt", "https://mediamarkt.pl/pl/search.html?query=outlet%20rtx%205070%20ti"),
    ("MediaMarkt", "https://mediamarkt.pl/pl/search.html?query=outlet%20rtx%205080"),
]

STORE_SEARCH_URLS: List[Tuple[str, str]] = [
    ("x-kom", "https://www.x-kom.pl/szukaj?q=rtx+5070+ti+32gb&sort_by=price_asc"),
    ("x-kom", "https://www.x-kom.pl/szukaj?q=rtx+5080+laptop&sort_by=price_asc"),
    ("x-kom", "https://www.x-kom.pl/szukaj?q=rtx+5090+laptop&sort_by=price_asc"),
    ("Media Expert", "https://www.mediaexpert.pl/search?query[menu_item]=&query[querystring]=rtx+5070+ti+32gb&sort=price_asc"),
    ("Media Expert", "https://www.mediaexpert.pl/search?query[menu_item]=&query[querystring]=rtx+5080+laptop&sort=price_asc"),
    ("Media Expert", "https://www.mediaexpert.pl/search?query[menu_item]=&query[querystring]=DXHG4EECC4SD"),
    ("Media Expert", "https://www.mediaexpert.pl/search?query[menu_item]=&query[querystring]=DYHG5EECC4SD"),
    ("Morele", "https://www.morele.net/wyszukiwarka/?q=rtx+5070+ti+32gb"),
    ("Morele", "https://www.morele.net/wyszukiwarka/?q=rtx+5080+laptop"),
    ("Morele", "https://www.morele.net/wyszukiwarka/?q=DYHG5EECC4SD"),
    ("Neonet", "https://www.neonet.pl/szukaj?q=rtx%205070%20ti"),
    ("Neonet", "https://www.neonet.pl/szukaj?q=rtx%205080"),
    ("Komputronik", "https://www.komputronik.pl/search/category/1?query=rtx+5070+ti"),
    ("Komputronik", "https://www.komputronik.pl/search/category/1?query=rtx+5080"),
    ("Delkom", "https://delkom.pl/szukaj?q=rtx+5070+ti"),
    ("Delkom", "https://delkom.pl/szukaj?q=rtx+5080"),
    ("Avans", "https://www.avans.pl/search?query[querystring]=rtx+5070+ti"),
    ("Avans", "https://www.avans.pl/search?query[querystring]=rtx+5080"),
    ("RTV Euro AGD", "https://www.euro.com.pl/search.bhtml?keyword=rtx%205070%20ti"),
    ("RTV Euro AGD", "https://www.euro.com.pl/search.bhtml?keyword=rtx%205080"),
    ("MediaMarkt", "https://mediamarkt.pl/pl/search.html?query=rtx%205070%20ti"),
    ("MediaMarkt", "https://mediamarkt.pl/pl/search.html?query=rtx%205080"),
    ("HP Store", "https://www.hp.com/pl-pl/shop/list.aspx?sel=NTB&fc_gpu_5070ti=1"),
    ("HP Store", "https://www.hp.com/pl-pl/shop/list.aspx?sel=NTB&fc_gpu_5080=1"),
    ("eLenovo", "https://elenovo.pl/szukaj?q=RTX+5070+Ti"),
    ("eLenovo", "https://elenovo.pl/szukaj?q=RTX+5080"),
    ("Allegro", "https://allegro.pl/kategoria/laptopy-491?string=rtx%205070%20ti%2032gb&stan=nowe&order=p"),
    ("Allegro", "https://allegro.pl/kategoria/laptopy-491?string=rtx%205080%2032gb&stan=nowe&order=p"),
]

PEPPER_URLS: List[str] = [
    "https://www.pepper.pl/grupa/laptopy",
    "https://www.pepper.pl/search?q=RTX+5070+Ti",
    "https://www.pepper.pl/search?q=RTX+5080+laptop",
    "https://www.pepper.pl/search?q=RTX+5090+laptop",
    "https://www.pepper.pl/search?q=C1LP1EA",
    "https://www.pepper.pl/search?q=DXHG4EECC4SD",
    "https://www.pepper.pl/search?q=DYHG5EECC4SD",
    "https://www.pepper.pl/search?q=CB8Z3EA",
]

CENEO_WATCH_URLS: List[str] = [
    "https://www.ceneo.pl/szukaj-DXHG4EECC4SD",
    "https://www.ceneo.pl/szukaj-DYHG5EECC4SD",
    "https://www.ceneo.pl/szukaj-CB8Z3EA",
    "https://www.ceneo.pl/szukaj-83LU0000PB",
    "https://www.ceneo.pl/szukaj-rtx+5070+ti+32gb+laptop;0112-0.htm",
    "https://www.ceneo.pl/szukaj-rtx+5080+32gb+laptop;0112-0.htm",
]

STEALTH_INIT_JS = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
Object.defineProperty(navigator, 'languages', { get: () => ['pl-PL', 'pl', 'en-US', 'en'] });
Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
window.chrome = { runtime: {} };
"""

COOKIE_REJECT_PATTERNS = [
    "Odrzucam niewymagane",
    "Odrzuć niewymagane",
    "Odrzuć wszystkie",
    "Nie wyrażam zgody",
    "Tylko niezbędne",
    "Kontynuuj bez zgody",
    "Odrzuć",
]

WAF_MARKERS = [
    "just a moment",
    "checking your browser",
    "attention required",
    "access denied",
    "datadome",
    "cf-browser-verification",
    "enable javascript and cookies to continue",
    "zostałeś zablokowany",
    "pardon our interruption",
]


# =============================================================================
# MODELE DANYCH
# =============================================================================

@dataclass
class RawCandidate:
    title: str
    url: str
    store: str
    snippet: str = ""
    listed_price: Optional[float] = None
    regular_price: Optional[float] = None
    coupon: str = ""
    is_outlet_hint: bool = False
    from_pepper: bool = False
    pepper_fresh_24h: bool = False
    pepper_url: str = ""


@dataclass
class VerifiedOffer:
    title: str
    mpn: str
    store: str
    url: str
    verified_on_store: bool
    final_price: float
    base_price: float
    regular_price: Optional[float] = None
    discount_pct: Optional[float] = None
    omnibus_price: Optional[float] = None
    low_3m_text: str = "historii cen nie udało się sprawdzić"
    low_3m_price: Optional[float] = None
    gpu_name: str = ""
    vram_gb: int = 0
    tgp_w: Optional[int] = None
    tgp_label: str = "TGP nieznane"
    ram_gb: int = 0
    ssd_label: str = "brak danych"
    screen_label: str = "brak danych"
    psu_included: bool = True
    psu_note: str = "tak"
    condition_label: str = "nowy"
    is_outlet: bool = False
    coupon: str = "brak"
    reason: str = ""
    gta_note: str = ""
    verdict: str = ""
    special_exempt_rule5: bool = False
    available_online: bool = False
    from_pepper_fresh_24h: bool = False
    dedup_key: str = ""


# =============================================================================
# FUNKCJE POMOCNICZE (PARSOWANIE CEN, SPECYFIKACJI, DOMEN)
# =============================================================================

def clean_ws(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ").replace("\u202f", " ")).strip()


def detect_store_from_url(url: str) -> Optional[str]:
    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        return None
    for domain, name in TRUSTED_DOMAINS.items():
        if host == domain or host.endswith("." + domain):
            return name
    return None


def parse_price(text: str) -> Optional[float]:
    if not text:
        return None
    s = clean_ws(text)
    matches = re.findall(r"(?<!\d)(\d{1,2}[\s.]?\d{3}(?:[,.]\d{2})?)(?!\d)", s)
    candidates: List[float] = []
    for m in matches:
        norm = m.replace(" ", "")
        if "," in norm and "." in norm:
            norm = norm.replace(".", "").replace(",", ".")
        elif "," in norm:
            norm = norm.replace(",", ".")
        elif norm.count(".") == 1 and len(norm.split(".")[1]) == 3:
            norm = norm.replace(".", "")
        try:
            val = float(norm)
            if 2500.0 <= val <= 35000.0:
                candidates.append(val)
        except ValueError:
            continue
    return candidates[0] if candidates else None


def parse_all_prices(text: str) -> List[float]:
    if not text:
        return []
    s = clean_ws(text)
    matches = re.findall(r"(?<!\d)(\d{1,2}[\s.]?\d{3}(?:[,.]\d{2})?)\s*(?:zł|pln|,-)?", s, re.I)
    out: List[float] = []
    for m in matches:
        norm = m.replace(" ", "")
        if "," in norm and "." in norm:
            norm = norm.replace(".", "").replace(",", ".")
        elif "," in norm:
            norm = norm.replace(",", ".")
        elif norm.count(".") == 1 and len(norm.split(".")[1]) == 3:
            norm = norm.replace(".", "")
        try:
            val = float(norm)
            if 2500.0 <= val <= 35000.0:
                out.append(val)
        except ValueError:
            continue
    return out


def detect_gpu(text: str) -> Tuple[str, int]:
    low = clean_ws(text).lower()
    if re.search(r"rtx\s*5090", low):
        return ("RTX 5090", 24)
    if re.search(r"rtx\s*5080", low):
        return ("RTX 5080", 16)
    if re.search(r"rtx\s*5070\s*ti", low):
        return ("RTX 5070 Ti", 12)
    if re.search(r"rtx\s*5070\b", low):
        # Zwykły RTX 5070 TYLKO gdy jednoznacznie potwierdzone 12 GB VRAM
        has_12gb_vram = bool(
            re.search(r"rtx\s*5070[^.,;\n]{0,35}12\s*gb", low)
            or re.search(r"12\s*gb\s*(?:gddr7|gddr6|vram)", low)
            or re.search(r"pamięć\s+karty\s+graficznej[^\d]{0,15}12\s*gb", low)
        )
        has_8gb_vram = bool(
            re.search(r"rtx\s*5070[^.,;\n]{0,35}8\s*gb", low)
            or re.search(r"8\s*gb\s*(?:gddr7|gddr6|vram)", low)
            or re.search(r"pamięć\s+karty\s+graficznej[^\d]{0,15}8\s*gb", low)
        )
        if has_12gb_vram and not has_8gb_vram:
            return ("RTX 5070 12 GB", 12)
    return ("", 0)


def detect_ram_gb(text: str) -> int:
    low = clean_ws(text).lower()
    # Najpierw szukaj jawnych etykiet RAM
    explicit = re.findall(
        r"(?:pamięć\s+ram|ram\s*:?|pamięć\s+operacyjna)[^\d]{0,20}(16|24|32|48|64|96|128)\s*gb",
        low,
    )
    if explicit:
        return max(int(x) for x in explicit)

    explicit2 = re.findall(r"(16|24|32|48|64|96|128)\s*gb\s*(?:ram|ddr5|lpddr5|so-dimm)", low)
    if explicit2:
        return max(int(x) for x in explicit2)

    # Typowy zapis w tytułach polskich sklepów: ".../32GB/1TB/..." lub "32GB 1TB"
    slash_match = re.findall(r"[/\s|](16|24|32|48|64|96|128)\s*gb[/\s|](?:512|1000|1024|1\s*tb|2\s*tb|4\s*tb)", low)
    if slash_match:
        return max(int(x) for x in slash_match)

    # Ogólne wyłapanie 32/48/64/96/128 GB (nie mylić z 12/16/24 GB VRAM)
    high_ram = re.findall(r"(?<!\d)(32|48|64|96|128)\s*gb(?!\s*(?:gddr|vram|ssd|emmc))", low)
    if high_ram:
        return max(int(x) for x in high_ram)

    if re.search(r"(?<!\d)(16|24)\s*gb(?!\s*(?:gddr|vram))", low):
        return 16
    return 0


def detect_ssd(text: str) -> str:
    low = clean_ws(text).lower()
    m = re.search(r"(?:ssd|dysk|nvme)?[^\d]{0,12}(512\s*gb|1\s*tb|2\s*tb|4\s*tb|1000\s*gb|1024\s*gb|2000\s*gb)", low)
    if m:
        val = m.group(1).upper().replace(" ", "")
        if val in ("1000GB", "1024GB"):
            return "1 TB"
        if val == "2000GB":
            return "2 TB"
        return val.replace("GB", " GB").replace("TB", " TB")
    return "brak danych"


def detect_screen(text: str) -> str:
    low = clean_ws(text).lower()
    m = re.search(r'(14|15\.6|16|17\.3|18)(?:[,.]\d)?\s*(?:"|cali|cala|\'\')', low)
    size = f'{m.group(1)}"' if m else ""
    panel = "OLED" if "oled" in low else ("Mini-LED" if "mini-led" in low or "miniled" in low else ("IPS" if "ips" in low else ""))
    hz_m = re.search(r"(144|165|240|300|360)\s*hz", low)
    hz = f"{hz_m.group(1)} Hz" if hz_m else ""
    parts = [p for p in (size, panel, hz) if p]
    return " ".join(parts) if parts else "brak danych"


def detect_mpn(text: str, url: str = "") -> str:
    combined = f"{text} {url}"
    patterns = [
        r"\b(C1LP1EA|CB8Z3EA|DXHG4EECC4SD|DYHG5EECC4SD|AA16-7802|83LU0000PB)\b",
        r"(?:kod\s+producenta|symbol\s+producenta|mpn|part\s+number)[^A-Z0-9]{1,15}([A-Z0-9][A-Z0-9._-]{4,20})",
        r"\b(D[A-Z0-9]{11})\b",  # Gigabyte
        r"\b([A-Z0-9]{7})(?:#AKD)?\b",  # HP (np. C1LP1EA, B88D7EA)
        r"\b(83[A-Z0-9]{8})\b",  # Lenovo
        r"\b(NH\.[A-Z0-9]{5}\.\d{3})\b",  # Acer
        r"\b(AA\d{2}-\d{4})\b",  # Alienware
        r"\b([A-Z0-9]{3,6}-\d{3}PL)\b",  # MSI
        r"\b(G\d{3}[A-Z]{2,3}-[A-Z0-9]{4,8})\b",  # ASUS ROG
    ]
    for pat in patterns:
        m = re.search(pat, combined, re.I)
        if m:
            code = m.group(1).upper().strip(".-_")
            if any(c.isdigit() for c in code) and any(c.isalpha() for c in code) and len(code) >= 6:
                if code not in {"RTX5070", "RTX5080", "RTX5090", "GEFORCE", "WINDOWS", "LPDDR5X", "FULLHD"}:
                    return code
    return "NIEZNANY"


def detect_tgp(text: str, mpn: str, title: str) -> Tuple[Optional[int], str]:
    low = clean_ws(text).lower()
    m = re.search(r"(?:tgp|moc\s+karty|maksymalna\s+moc\s+karty)[^\d]{0,30}(\d{2,3})\s*w\b", low)
    if m:
        w = int(m.group(1))
        if 60 <= w <= 200:
            return (w, f"{w} W")

    if mpn.upper() in KNOWN_TGP:
        return KNOWN_TGP[mpn.upper()]

    title_low = title.lower()
    for key, val in KNOWN_TGP.items():
        if key.lower() in title_low:
            return val

    return (None, "TGP nieznane")


def is_waf_blocked(html: str, title: str = "") -> bool:
    sample = f"{title} {html[:4000]}".lower()
    return any(marker in sample for marker in WAF_MARKERS)


def has_foreign_keyboard(text: str) -> bool:
    low = clean_ws(text).lower()
    return bool(re.search(r"\b(qwertz|układ\s+klawiatury[:\s]*(?:de|niemiecki|azerty|fr|uk)|klawiatura\s+(?:niemiecka|qwertz|azerty))", low))


def is_non_laptop(text: str) -> bool:
    low = clean_ws(text).lower()
    bad_starts = (
        "karta graficzna",
        "komputer stacjonarny",
        "komputer gamingowy",
        "zestaw komputerowy",
        "pc ",
        "desktop",
        "obudowa",
        "zasilacz",
        "monitor",
    )
    if any(low.startswith(b) for b in bad_starts):
        return True
    if ("karta graficzna" in low or "komputer stacjonarny" in low) and "laptop" not in low and "notebook" not in low:
        return True
    return False


# =============================================================================
# PRZEGLĄDARKA PLAYWRIGHT (COOKIES, POBIERANIE, JSON-LD)
# =============================================================================

async def dismiss_cookies(page: Page) -> None:
    for label in COOKIE_REJECT_PATTERNS:
        try:
            btn = page.get_by_role("button", name=re.compile(label, re.I)).first
            if await btn.is_visible(timeout=400):
                await btn.click(timeout=1000)
                await page.wait_for_timeout(300)
                return
        except Exception:
            continue


async def fetch_page_content(
    ctx: BrowserContext, url: str, scroll: bool = True, wait_ms: int = 2500
) -> Tuple[str, str, str, bool]:
    """Zwraca (final_url, html, visible_text, blocked)."""
    page = await ctx.new_page()
    try:
        resp = await page.goto(url, wait_until="domcontentloaded", timeout=25000)
        await page.wait_for_timeout(wait_ms)
        await dismiss_cookies(page)
        if scroll:
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight * 0.5)")
            await page.wait_for_timeout(900)
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await page.wait_for_timeout(900)
        final_url = page.url
        html = await page.content()
        title = await page.title()
        status = resp.status if resp else 0
        blocked = status in (403, 429, 503) or is_waf_blocked(html, title)
        visible_text = await page.inner_text("body") if not blocked else ""
        return final_url, html, clean_ws(visible_text), blocked
    except Exception:
        return url, "", "", True
    finally:
        await page.close()


def extract_json_ld_products(html: str) -> List[dict]:
    soup = BeautifulSoup(html, "lxml")
    products: List[dict] = []
    for script in soup.find_all("script", type="application/ld+json"):
        raw = script.string or script.get_text()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                t = node.get("@type")
                if t == "Product" or (isinstance(t, list) and "Product" in t):
                    products.append(node)
                if "@graph" in node and isinstance(node["@graph"], list):
                    stack.extend(node["@graph"])
            elif isinstance(node, list):
                stack.extend(node)
    return products


# =============================================================================
# SKANERY ŹRÓDEŁ (CZĘŚĆ A: OUTLETY, CZĘŚĆ B: SKLEPY, PEPPER, CENEO, HP C1LP1EA)
# =============================================================================

async def scrape_listing_page(
    ctx: BrowserContext, url: str, store: str, is_outlet: bool
) -> List[RawCandidate]:
    final_url, html, _, blocked = await fetch_page_content(ctx, url, scroll=True, wait_ms=2500)
    if blocked or not html:
        return []

    soup = BeautifulSoup(html, "lxml")
    found: List[RawCandidate] = []
    seen_urls: Set[str] = set()

    # Uniwersalne wyłuskiwanie kart produktów (działa przy zmianach klas CSS)
    card_selectors = [
        "article",
        "[data-product-id]",
        "[data-offer-id]",
        "[class*='product-box']",
        "[class*='offer-box']",
        "[class*='ProductCard']",
        "[class*='productCard']",
        "[class*='cat-product']",
        "li[class*='product']",
        "div[class*='product-item']",
    ]

    cards = []
    for sel in card_selectors:
        matched = soup.select(sel)
        if matched:
            cards.extend(matched)

    # Fallback: wszystkie linki produktowe ze stron
    if not cards:
        cards = soup.find_all("a", href=True)

    watch_regex = re.compile(
        r"(rtx\s*50(?:70|80|90)|c1lp1ea|dxhg4eecc4sd|dyhg5eecc4sd|cb8z3ea|aa16-7802|16iax10h)",
        re.I,
    )

    for card in cards:
        card_text = clean_ws(card.get_text(" "))
        if not watch_regex.search(card_text):
            continue
        if is_non_laptop(card_text):
            continue

        link_el = card if card.name == "a" else card.find("a", href=True)
        if not link_el or not link_el.get("href"):
            continue
        href = urljoin(final_url, link_el["href"]).split("#")[0]
        if href in seen_urls or not detect_store_from_url(href):
            continue
        seen_urls.add(href)

        title = clean_ws(link_el.get("title") or link_el.get_text(" ") or card_text[:140])
        if len(title) < 8:
            title = card_text[:140]

        prices = parse_all_prices(card_text)
        listed_price = min(prices) if prices else None
        regular_price = max(prices) if len(prices) >= 2 and max(prices) > min(prices) else None

        # Neonet outlet: "Nowy <cena>" i cena outletowa
        if store == "Neonet" and is_outlet:
            m_new = re.search(r"Nowy\s+([\d\s]+[,.]?\d{0,2})", card_text, re.I)
            if m_new:
                rp = parse_price(m_new.group(1))
                if rp:
                    regular_price = rp

        found.append(
            RawCandidate(
                title=title,
                url=href,
                store=detect_store_from_url(href) or store,
                snippet=card_text[:500],
                listed_price=listed_price,
                regular_price=regular_price,
                is_outlet_hint=is_outlet or ("outlet" in card_text.lower()) or ("outlet" in href.lower()),
            )
        )

    return found


async def scrape_pepper(ctx: BrowserContext) -> List[RawCandidate]:
    results: List[RawCandidate] = []
    seen_threads: Set[str] = set()
    watch_regex = re.compile(
        r"(rtx\s*50(?:70|80|90)|c1lp1ea|dxhg4eecc4sd|dyhg5eecc4sd|cb8z3ea|aa16-7802|omen\s*max|legion\s*pro)",
        re.I,
    )

    for url in PEPPER_URLS:
        _, html, _, blocked = await fetch_page_content(ctx, url, scroll=True, wait_ms=2200)
        if blocked or not html:
            continue

        soup = BeautifulSoup(html, "lxml")
        for art in soup.select("article.thread, article[id^='thread_']"):
            classes = " ".join(art.get("class", [])).lower()
            text = clean_ws(art.get_text(" "))
            if "expired" in classes or "wygasł" in text.lower() or "zakończon" in text.lower():
                continue
            if not watch_regex.search(text):
                continue
            if is_non_laptop(text):
                continue

            title_a = art.select_one("a.thread-title--list, a[class*='thread-title'], a[href*='/promocje/']")
            if not title_a or not title_a.get("href"):
                continue
            thread_url = urljoin("https://www.pepper.pl", title_a["href"])
            if thread_url in seen_threads:
                continue
            seen_threads.add(thread_url)

            title = clean_ws(title_a.get_text(" "))
            price_el = art.select_one(".thread-price, [class*='thread-price']")
            old_el = art.select_one(".mute--text.text--lineThrough, [class*='lineThrough']")
            coupon_el = art.select_one("input[value], [class*='voucher']")
            merchant_el = art.select_one("[data-t='merchantLink'], .cept-merchant-name")

            listed_price = parse_price(price_el.get_text(" ")) if price_el else parse_price(text)
            regular_price = parse_price(old_el.get_text(" ")) if old_el else None
            coupon = ""
            if coupon_el:
                coupon = clean_ws(coupon_el.get("value") or coupon_el.get_text(" "))

            # Sprawdzenie świeżości (< 24h) — m.in. pod wyjątek Media Expert DXHG4EECC4SD
            fresh_24h = bool(
                re.search(r"(\d+\s*(?:min|sek|godz|h\b|m\b)|przed\s+chwilą|dzisiaj|wczoraj)", text.lower())
            )

            # Link przekierowania do sklepu
            visit_a = art.select_one("a[href*='/visit/']")
            target_url = urljoin("https://www.pepper.pl", visit_a["href"]) if visit_a else thread_url

            store_name = clean_ws(merchant_el.get_text(" ")) if merchant_el else ""
            if not store_name:
                for _, sname in TRUSTED_DOMAINS.items():
                    if sname.lower() in text.lower():
                        store_name = sname
                        break

            # Rozwiąż docelowy URL sklepu z Peppera
            resolved_url = target_url
            if "/visit/" in target_url:
                try:
                    p = await ctx.new_page()
                    await p.goto(target_url, wait_until="domcontentloaded", timeout=15000)
                    await p.wait_for_timeout(1200)
                    resolved_url = p.url
                    await p.close()
                except Exception:
                    pass

            detected_store = detect_store_from_url(resolved_url) or store_name
            if not detected_store:
                continue

            results.append(
                RawCandidate(
                    title=title,
                    url=resolved_url,
                    store=detected_store,
                    snippet=text[:600],
                    listed_price=listed_price,
                    regular_price=regular_price,
                    coupon=coupon,
                    is_outlet_hint="outlet" in text.lower(),
                    from_pepper=True,
                    pepper_fresh_24h=fresh_24h,
                    pepper_url=thread_url,
                )
            )

    return results


async def scrape_ceneo_listings(ctx: BrowserContext) -> List[RawCandidate]:
    results: List[RawCandidate] = []
    seen: Set[str] = set()
    for url in CENEO_WATCH_URLS:
        _, html, _, blocked = await fetch_page_content(ctx, url, scroll=True, wait_ms=2200)
        if blocked or not html:
            continue
        soup = BeautifulSoup(html, "lxml")
        for row in soup.select(".cat-prod-row, .product-offer, [data-pid]"):
            text = clean_ws(row.get_text(" "))
            if is_non_laptop(text):
                continue
            gpu, _ = detect_gpu(text)
            mpn = detect_mpn(text)
            if not gpu and mpn == "NIEZNANY":
                continue
            price = parse_price(text)
            if price and price > 10200:
                continue
            a = row.select_one("a.go-to-product, a[href^='/']")
            if not a or not a.get("href"):
                continue
            prod_url = urljoin("https://www.ceneo.pl", a["href"])
            if prod_url in seen:
                continue
            seen.add(prod_url)

            # Wejdź na stronę produktu w Ceneo i pobierz oferty ze sklepów z listy zaufanych
            _, phtml, _, pblocked = await fetch_page_content(ctx, prod_url, scroll=False, wait_ms=2000)
            if pblocked or not phtml:
                continue
            psoup = BeautifulSoup(phtml, "lxml")
            ptitle = clean_ws(psoup.title.get_text(" ")) if psoup.title else text[:120]
            for offer in psoup.select(".product-offer__container, li.product-offers__list__item"):
                otext = clean_ws(offer.get_text(" "))
                oprice = parse_price(otext)
                if not oprice or oprice > 10200:
                    continue
                matched_store = ""
                for _, sname in TRUSTED_DOMAINS.items():
                    if sname.lower() in otext.lower():
                        matched_store = sname
                        break
                if not matched_store:
                    continue
                go_a = offer.select_one("a[href*='/Click/'], a.go-to-shop")
                if not go_a or not go_a.get("href"):
                    continue
                click_url = urljoin("https://www.ceneo.pl", go_a["href"])
                results.append(
                    RawCandidate(
                        title=ptitle,
                        url=click_url,
                        store=matched_store,
                        snippet=f"{ptitle} {otext}"[:500],
                        listed_price=oprice,
                        is_outlet_hint="outlet" in otext.lower(),
                    )
                )
    return results


async def check_hp_c1lp1ea_direct(ctx: BrowserContext) -> Optional[VerifiedOffer]:
    """Dedykowane sprawdzenie HP OMEN MAX 16-ah0219nw (C1LP1EA) w HP Store."""
    final_url, html, text, blocked = await fetch_page_content(
        ctx, HP_OMEN_C1LP1EA_URL, scroll=True, wait_ms=3000
    )
    if blocked or not html:
        return None

    low = text.lower()
    products = extract_json_ld_products(html)
    json_instock = False
    json_price: Optional[float] = None
    for p in products:
        offers = p.get("offers", {})
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        avail = str(offers.get("availability", "")).lower()
        if "instock" in avail:
            json_instock = True
        if offers.get("price"):
            try:
                json_price = float(str(offers["price"]).replace(",", "."))
            except ValueError:
                pass

    unavailable_markers = (
        "brak w magazynie",
        "produkt niedostępny",
        "chwilowo niedostępny",
        "powiadom mnie",
        "wyprzedany",
        "out of stock",
    )
    has_unavail = any(m in low for m in unavailable_markers)
    has_buy_btn = any(m in low for m in ("dodaj do koszyka", "kup teraz", "do koszyka"))

    available = (json_instock or has_buy_btn) and not has_unavail
    if not available:
        return None

    price = json_price or parse_price(text) or 8699.0
    student_est = round(price * 0.80, 2)
    return VerifiedOffer(
        title="HP OMEN MAX 16-ah0219nw (Ultra 7 255HX, RTX 5070 Ti, 32 GB, 1 TB, OLED 240 Hz)",
        mpn="C1LP1EA",
        store="HP Store",
        url=final_url,
        verified_on_store=True,
        final_price=price,
        base_price=price,
        regular_price=8699.0,
        discount_pct=round((1 - price / 8699.0) * 100, 1) if price < 8699.0 else 0.0,
        omnibus_price=None,
        low_3m_text="wyjątek C1LP1EA – powrót dostępności (w HP Student Store ok. 6 959 zł)",
        gpu_name="RTX 5070 Ti",
        vram_gb=12,
        tgp_w=140,
        tgp_label="140–175 W",
        ram_gb=32,
        ssd_label="1 TB",
        screen_label='16" OLED 240 Hz',
        psu_included="bez zasilacza" not in low,
        psu_note="nie (dolicz 199–399 zł)" if "bez zasilacza" in low else "tak",
        condition_label="nowy",
        is_outlet=False,
        coupon="zniżka studencka HP Student Store ~20%",
        reason=f"Wróciła dostępność online C1LP1EA – ze zniżką studencką ~20% wyjdzie ok. {student_est:.0f} zł.",
        gta_note="RTX 5070 Ti 140 W – 60 FPS z DLSS Quality realne",
        verdict="Brać od razu przez HP Student Store, zanim znów zniknie z magazynu.",
        special_exempt_rule5=True,
        available_online=True,
        dedup_key="C1LP1EA|HP Store",
    )


# =============================================================================
# WERYFIKACJA KANDYDATA NA STRONIE SKLEPU + HISTORIA CEN 3 MIESIĄCE (ZASADA 5)
# =============================================================================

async def check_3_month_price_history(
    ctx: BrowserContext, mpn: str
) -> Tuple[Optional[float], str]:
    """Sprawdza najniższą cenę modelu (MPN) z ostatnich 90 dni (baza znanych + Pepper + Ceneo)."""
    best_price: Optional[float] = None
    best_desc = "historii cen nie udało się sprawdzić"

    if mpn in KNOWN_3M_LOWS:
        entry = KNOWN_3M_LOWS[mpn]
        best_price = float(entry["price"])
        best_desc = f"{best_price:.2f} zł ({entry['store']}, {entry['date']})"

    if mpn == "NIEZNANY":
        return best_price, best_desc

    cutoff = datetime.now(WARSAW_TZ) - timedelta(days=90)

    # 1. Sprawdzenie historii na Pepper.pl po kodzie producenta
    pepper_search = f"https://www.pepper.pl/search?q={mpn}"
    _, html, _, blocked = await fetch_page_content(ctx, pepper_search, scroll=False, wait_ms=1800)
    if not blocked and html:
        soup = BeautifulSoup(html, "lxml")
        for art in soup.select("article.thread, article[id^='thread_']"):
            text = clean_ws(art.get_text(" "))
            if mpn.lower() not in text.lower():
                continue
            price_el = art.select_one(".thread-price, [class*='thread-price']")
            p = parse_price(price_el.get_text(" ")) if price_el else parse_price(text)
            if not p:
                continue
            # Sprawdź datę wpisu jeśli jest widoczna (np. "12 gru", "1 paź")
            merch_el = art.select_one("[data-t='merchantLink'], .cept-merchant-name")
            merch = clean_ws(merch_el.get_text(" ")) if merch_el else "Pepper"
            # Odrzuć wpisy wyraźnie starsze niż 3 miesiące (np. z 2025 lub sprzed września 2026)
            if re.search(r"\b(2024|2025|sty|lut|mar|kwi|maj|cze|lip|sie)\b", text.lower()):
                continue
            if any(s.lower() in merch.lower() for s in TRUSTED_DOMAINS.values()) or merch == "Pepper":
                if best_price is None or p < best_price:
                    best_price = p
                    best_desc = f"{p:.2f} zł ({merch}, wpis Pepper < 3 mies.)"

    # 2. Sprawdzenie najniższej oferty na Ceneo
    ceneo_url = f"https://www.ceneo.pl/szukaj-{mpn}"
    _, chtml, _, cblocked = await fetch_page_content(ctx, ceneo_url, scroll=False, wait_ms=1800)
    if not cblocked and chtml:
        csoup = BeautifulSoup(chtml, "lxml")
        first_price = None
        for row in csoup.select(".cat-prod-row, .product-offer"):
            rtext = clean_ws(row.get_text(" "))
            if mpn.lower() in rtext.lower():
                p = parse_price(rtext)
                if p and (first_price is None or p < first_price):
                    first_price = p
        if first_price is not None and (best_price is None or first_price < best_price):
            best_price = first_price
            best_desc = f"{first_price:.2f} zł (Ceneo, aktualne zestawienie)"

    _ = cutoff
    return best_price, best_desc


async def verify_candidate(
    ctx: BrowserContext, cand: RawCandidate
) -> Optional[VerifiedOffer]:
    final_url, html, text, blocked = await fetch_page_content(
        ctx, cand.url, scroll=True, wait_ms=2500
    )

    verified_on_store = not blocked and bool(text)
    full_text = f"{cand.title} {cand.snippet} {text}" if verified_on_store else f"{cand.title} {cand.snippet}"
    low = full_text.lower()

    store = detect_store_from_url(final_url) or cand.store
    if store not in TRUSTED_DOMAINS.values():
        return None

    # Wykluczenie rzeczy niebędących laptopami i zagranicznych klawiatur
    if is_non_laptop(full_text) or has_foreign_keyboard(full_text):
        return None

    # KRYTERIUM 1: GPU >= 12 GB VRAM
    gpu_name, vram_gb = detect_gpu(full_text)
    if not gpu_name or vram_gb < 12:
        return None

    # Kod producenta (MPN)
    mpn = detect_mpn(full_text, final_url)
    if mpn in BLACKLISTED_MPNS:
        return None

    # KRYTERIUM 4: RAM MINIMUM 32 GB
    ram_gb = detect_ram_gb(full_text)
    if ram_gb < 32:
        return None

    # Dane z JSON-LD (jeśli strona się otworzyła)
    json_price: Optional[float] = None
    json_instock: Optional[bool] = None
    json_mpn: str = ""
    if verified_on_store:
        for p in extract_json_ld_products(html):
            if p.get("mpn"):
                json_mpn = str(p["mpn"]).strip().upper()
            elif p.get("sku") and mpn == "NIEZNANY":
                json_mpn = str(p["sku"]).strip().upper()
            offers = p.get("offers", {})
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            if offers.get("price"):
                try:
                    json_price = float(str(offers["price"]).replace(",", "."))
                except ValueError:
                    pass
            avail = str(offers.get("availability", "")).lower()
            if "instock" in avail:
                json_instock = True
            elif "outofstock" in avail or "discontinued" in avail or "preorder" in avail:
                json_instock = False

    if json_mpn and mpn == "NIEZNANY":
        mpn = json_mpn
    if mpn in BLACKLISTED_MPNS:
        return None

    # KRYTERIUM 3: Dostępność online, Allegro Super Sprzedawca, stan (nowy / dopuszczalny outlet)
    if store == "Allegro" and verified_on_store:
        if "super sprzedawca" not in low:
            return None

    is_outlet = cand.is_outlet_hint or ("outlet" in final_url.lower()) or ("produkt z outletu" in low)
    if is_outlet:
        forbidden_outlet = (
            "używany",
            "odnowiony",
            "refurbished",
            "powystawowy",
            "ślady użytkowania",
            "widoczne rysy",
            "otarcia",
            "niekompletny",
            "brak gwarancji",
        )
        allowed_outlet = (
            "produkt nowy",
            "doskonały",
            "nowy (wycofany)",
            "uszkodzone opakowanie",
            "defekt opakowania",
            "opakowanie zastępcze",
            "pełna gwarancja",
            "gwarancja producenta",
        )
        if any(bad in low for bad in forbidden_outlet):
            return None
        if verified_on_store and not any(ok in low for ok in allowed_outlet):
            return None
        condition_label = "outlet – nowy, uszkodzone opakowanie"
    else:
        if any(w in low for w in ("stan: używany", "używany", "odnowiony", "refurbished", "powystawowy")):
            return None
        condition_label = "nowy"

    # Dostępność online
    unavailable_markers = (
        "produkt niedostępny",
        "chwilowo niedostępny",
        "towar niedostępny",
        "powiadom o dostępności",
        "powiadom mnie",
        "tylko w salonach",
        "tylko w salonie",
        "tylko w sklepach stacjonarnych",
        "wyłącznie w sklepach stacjonarnych",
        "przedsprzedaż",
        "preorder",
        "produkt archiwalny",
        "wyprzedany",
        "brak w magazynie",
        "oferta zakończona",
    )
    if verified_on_store:
        if json_instock is False or any(m in low for m in unavailable_markers):
            return None
        has_cart = any(m in low for m in ("dodaj do koszyka", "do koszyka", "kup teraz", "zamów"))
        if not has_cart and json_instock is not True:
            return None

    # CENA PODSTAWOWA, REGULARNA, OMNIBUS, ZASILACZ
    base_price = json_price or cand.listed_price or parse_price(text)
    if not base_price:
        return None

    # Zasilacz (HP/HyperX bez zasilacza -> dolicz 299 zł)
    no_psu = bool(re.search(r"(bez\s+zasilacza|brak\s+zasilacza|zasilacz\s+sprzedawany\s+oddzielnie)", low))
    psu_extra = 299.0 if no_psu else 0.0
    final_price = round(base_price + psu_extra, 2)

    # Omnibus 30 dni
    omnibus_price: Optional[float] = None
    m_omni = re.search(
        r"najniższa\s+cena\s+z\s+(?:ostatnich\s+)?30\s+dni[^\d]{0,35}(\d{1,2}[\s.]?\d{3}(?:[,.]\d{2})?)",
        low,
    )
    if m_omni:
        omnibus_price = parse_price(m_omni.group(1))

    # Cena regularna / przekreślona
    regular_price = cand.regular_price
    if verified_on_store and not regular_price:
        soup = BeautifulSoup(html, "lxml")
        for sel in ("del", "s", "[class*='old-price']", "[class*='regular-price']", "[class*='price-before']"):
            el = soup.select_one(sel)
            if el:
                rp = parse_price(el.get_text(" "))
                if rp and rp > base_price:
                    regular_price = rp
                    break
        if not regular_price and store == "Neonet" and is_outlet:
            m_neo = re.search(r"nowy\s+(\d{1,2}[\s.]?\d{3}(?:[,.]\d{2})?)", low)
            if m_neo:
                regular_price = parse_price(m_neo.group(1))

    discount_pct: Optional[float] = None
    if regular_price and regular_price > base_price:
        discount_pct = round((1.0 - base_price / regular_price) * 100.0, 1)

    # =========================================================================
    # SZCZEGÓLNE MODELE I ZNANE FAŁSZYWE ALARMY
    # =========================================================================
    exempt_rule5 = False

    # 1. HP OMEN MAX C1LP1EA
    if mpn == "C1LP1EA":
        exempt_rule5 = True
    else:
        # Powyżej 10 000 zł NIGDY nie zgłaszaj
        if final_price > 10000.0:
            return None

    # 2. Gigabyte Gaming A16 Pro DXHG4EECC4SD (RTX 5070 Ti)
    if mpn == "DXHG4EECC4SD":
        if "18672665854" in final_url and not verified_on_store:
            return None
        if store == "Media Expert":
            if final_price >= 7649.0 and not cand.pepper_fresh_24h:
                return None
        if final_price > 7700.0:
            return None
        # Reguła specjalna: dowolny sklep online <= 7 700 zł (wyjątek od historii outletu Morele 6 999 zł)
        exempt_rule5 = True

    # 3. Gigabyte Gaming A16 Pro DYH DYHG5EECC4SD (RTX 5080 115 W)
    if mpn == "DYHG5EECC4SD":
        if final_price > 8999.0:
            return None

    # 4. HP OMEN MAX 16-AK0008NW CB8Z3EA
    if mpn == "CB8Z3EA":
        if final_price > 7500.0:
            return None

    # 5. Lenovo Legion Pro 5 16IAX10H z RTX 5070 Ti
    if "16iax10h" in low and gpu_name == "RTX 5070 Ti":
        if final_price > 7500.0:
            return None

    # =========================================================================
    # KRYTERIUM 2: PROGI CENOWE I RABAT 40%
    # =========================================================================
    if mpn != "C1LP1EA":
        if final_price <= 7500.0:
            pass  # 2a: okazja przy każdej karcie >= 12 GB VRAM
        elif mpn == "DXHG4EECC4SD" and final_price <= 7700.0:
            pass  # reguła specjalna DXHG4EECC4SD
        elif gpu_name in ("RTX 5080", "RTX 5090") and final_price <= 10000.0:
            pass  # 2b: RTX 5080 / 5090 do 10 000 zł
        elif gpu_name in ("RTX 5070 Ti", "RTX 5070 12 GB") and 7500.0 < final_price <= 10000.0:
            # 2c: TYLKO gdy realny rabat >= 40% względem ceny regularnej i nie jest pozorny wg Omnibus
            if not discount_pct or discount_pct < 40.0:
                return None
            if omnibus_price and omnibus_price < base_price * 1.15:
                return None  # pozorny rabat (Omnibus bliski obecnej ceny)
        else:
            return None

    # =========================================================================
    # KRYTERIUM 5: BRAK NIŻSZEJ CENY W OSTATNICH 3 MIESIĄCACH
    # =========================================================================
    low_3m_price, low_3m_text = await check_3_month_price_history(ctx, mpn)
    if not exempt_rule5 and low_3m_price is not None:
        # Odrzuć, jeśli w ciągu ostatnich 3 mies. było taniej niż obecna cena końcowa
        if low_3m_price < final_price:
            return None

    # TGP, dysk, ekran, notatka GTA VI i werdykt
    tgp_w, tgp_label = detect_tgp(full_text, mpn, cand.title)
    if tgp_w is not None and tgp_w <= 115:
        tgp_label = f"{tgp_label} (słabsza wersja)"

    ssd_label = detect_ssd(full_text)
    screen_label = detect_screen(full_text)

    if gpu_name == "RTX 5090":
        gta_note = f"RTX 5090 {tgp_label} – bardzo duży zapas na 60 FPS w GTA VI w 1440p"
    elif gpu_name == "RTX 5080":
        if tgp_w is not None and tgp_w <= 115:
            gta_note = "RTX 5080 wersja 115 W – nieco słabsza od pełnego 175 W, 60 FPS z DLSS realne"
        else:
            gta_note = f"RTX 5080 ({tgp_label}) – pewny zapas na 60 FPS w GTA VI z DLSS"
    elif gpu_name == "RTX 5070 Ti":
        if tgp_w is not None and tgp_w <= 115:
            gta_note = "wersja 115 W – nieco słabsza, 60 FPS raczej tylko z DLSS Balanced/Performance"
        else:
            gta_note = f"RTX 5070 Ti ({tgp_label}) – 60 FPS z DLSS Quality realne"
    else:
        gta_note = f"RTX 5070 12 GB ({tgp_label}) – 12 GB VRAM wystarczy na tekstury, 60 FPS z DLSS"

    if final_price <= 7500:
        reason = f"Mocna cena końcowa {final_price:.0f} zł za {gpu_name} (12+ GB VRAM) i {ram_gb} GB RAM – wyraźnie poniżej rynku (ok. 9 200+ zł)."
    elif gpu_name in ("RTX 5080", "RTX 5090"):
        reason = f"{gpu_name} z {ram_gb} GB RAM poniżej 10 000 zł (rynkowa norma w Polsce to 12–15 tys. zł)."
    else:
        reason = f"Realna promocja -{discount_pct:.0f}% względem ceny regularnej {regular_price:.0f} zł."

    if verified_on_store and final_price <= 7500 and (tgp_w is None or tgp_w > 115):
        verdict = "Warto brać od razu – bardzo dobra cena i pełne parametry pod GTA VI."
    elif not verified_on_store:
        verdict = "Wejdź od razu w link i potwierdź dostępność w koszyku, bo strona zablokowała automatyczny podgląd."
    else:
        verdict = "Warto rozważyć szybki zakup, szczególnie jeśli zależy Ci na tej konfiguracji w grudniu."

    key_id = mpn if mpn != "NIEZNANY" else hashlib.md5(final_url.encode()).hexdigest()[:10]
    dedup_key = f"{key_id}|{store}"

    return VerifiedOffer(
        title=cand.title[:120],
        mpn=mpn,
        store=store,
        url=final_url,
        verified_on_store=verified_on_store,
        final_price=final_price,
        base_price=base_price,
        regular_price=regular_price,
        discount_pct=discount_pct,
        omnibus_price=omnibus_price,
        low_3m_text=low_3m_text,
        low_3m_price=low_3m_price,
        gpu_name=gpu_name,
        vram_gb=vram_gb,
        tgp_w=tgp_w,
        tgp_label=tgp_label,
        ram_gb=ram_gb,
        ssd_label=ssd_label,
        screen_label=screen_label,
        psu_included=not no_psu,
        psu_note="nie (doliczono ~299 zł)" if no_psu else "tak",
        condition_label=condition_label,
        is_outlet=is_outlet,
        coupon=cand.coupon or "brak",
        reason=reason,
        gta_note=gta_note,
        verdict=verdict,
        special_exempt_rule5=exempt_rule5,
        available_online=True,
        from_pepper_fresh_24h=cand.pepper_fresh_24h,
        dedup_key=dedup_key,
    )


# =============================================================================
# DEDUPLIKACJA (SEEN_OFFERS) I POWIADOMIENIE NTFY
# =============================================================================

def load_seen() -> Dict[str, dict]:
    if not SEEN_FILE.exists():
        return {}
    try:
        return json.loads(SEEN_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_seen(data: Dict[str, dict]) -> None:
    SEEN_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def should_notify(offer: VerifiedOffer, seen: Dict[str, dict]) -> bool:
    prev = seen.get(offer.dedup_key)
    if not prev:
        return True
    prev_price = float(prev.get("price", 999999))
    prev_avail = bool(prev.get("available", True))
    # Ponowne zgłoszenie TYLKO gdy cena spadła o min. 100 zł albo wróciła dostępność
    if offer.final_price <= prev_price - 100.0:
        return True
    if not prev_avail and offer.available_online:
        return True
    return False


def format_offer_message(offer: VerifiedOffer) -> str:
    status_str = "potwierdzona na stronie sklepu" if offer.verified_on_store else "niezweryfikowana na stronie sklepu"
    reg_str = (
        f"{offer.regular_price:.2f} zł (-{offer.discount_pct:.1f}%)"
        if offer.regular_price and offer.discount_pct
        else "brak danych"
    )
    omni_str = f"{offer.omnibus_price:.2f} zł" if offer.omnibus_price else "brak danych"
    lines = [
        f"{offer.title} [{offer.mpn}]",
        f"Sklep: {offer.store} | {status_str}",
        f"Link: {offer.url}",
        f"Cena końcowa: {offer.final_price:.2f} zł | Regularna: {reg_str} | Omnibus 30 dni: {omni_str}",
        f"Najniższa z 3 mies.: {offer.low_3m_text}",
        f"GPU: {offer.gpu_name} ({offer.vram_gb} GB VRAM, {offer.tgp_label}) | RAM/SSD/Ekran: {offer.ram_gb} GB / {offer.ssd_label} / {offer.screen_label}",
        f"Zasilacz: {offer.psu_note} | Stan: {offer.condition_label} | Kod: {offer.coupon}",
        f"Dlaczego okazja: {offer.reason}",
        f"GTA VI: {offer.gta_note}",
        f"Werdykt: {offer.verdict}",
    ]
    return "\n".join(lines)


async def send_ntfy_notification(offers: List[VerifiedOffer]) -> None:
    if not NTFY_TOPIC or not offers:
        return
    offers.sort(key=lambda o: o.final_price)
    best = offers[0]
    short_title = f"OKAZJA: {best.gpu_name} {best.mpn} – {best.final_price:.0f} zł – {best.store}"[:75]
    body = "\n\n---\n\n".join(format_offer_message(o) for o in offers)

    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            f"{NTFY_BASE_URL}/{NTFY_TOPIC}",
            content=body.encode("utf-8"),
            headers={
                "Title": short_title.encode("utf-8"),
                "Priority": "high",
                "Tags": "computer,fire",
                "Click": best.url,
            },
        )
        resp.raise_for_status()


# =============================================================================
# GŁÓWNY PRZEBIEG
# =============================================================================

async def run() -> None:
    seen = load_seen()
    now_str = datetime.now(WARSAW_TZ).strftime("%Y-%m-%d %H:%M")

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=True,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
        )
        ctx = await browser.new_context(
            locale="pl-PL",
            timezone_id="Europe/Warsaw",
            viewport={"width": 1366, "height": 900},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/132.0.0.0 Safari/537.36"
            ),
        )
        await ctx.add_init_script(STEALTH_INIT_JS)

        sem = asyncio.Semaphore(3)

        async def run_limited(coro):
            async with sem:
                return await coro

        # 1. Równoległe skanowanie: HP C1LP1EA + Outlety (Część A) + Sklepy (Część B) + Pepper + Ceneo
        c1lp1ea_task = asyncio.create_task(run_limited(check_hp_c1lp1ea_direct(ctx)))
        outlet_tasks = [
            asyncio.create_task(run_limited(scrape_listing_page(ctx, u, s, True)))
            for s, u in OUTLET_URLS
        ]
        store_tasks = [
            asyncio.create_task(run_limited(scrape_listing_page(ctx, u, s, False)))
            for s, u in STORE_SEARCH_URLS
        ]
        pepper_task = asyncio.create_task(run_limited(scrape_pepper(ctx)))
        ceneo_task = asyncio.create_task(run_limited(scrape_ceneo_listings(ctx)))

        c1lp1ea_offer = await c1lp1ea_task
        all_raw: List[RawCandidate] = []
        for t in outlet_tasks + store_tasks:
            all_raw.extend(await t)
        all_raw.extend(await pepper_task)
        all_raw.extend(await ceneo_task)

        # Deduplikacja kandydatów po URL przed wejściem na stronę produktu
        unique_candidates: Dict[str, RawCandidate] = {}
        for c in all_raw:
            key = c.url.split("?")[0].rstrip("/")
            if key not in unique_candidates or c.from_pepper:
                unique_candidates[key] = c

        # 2. Wejście na stronę każdego kandydata i pełna weryfikacja wszystkich reguł
        verify_tasks = [
            asyncio.create_task(run_limited(verify_candidate(ctx, cand)))
            for cand in unique_candidates.values()
        ]
        verified_offers: List[VerifiedOffer] = []
        if c1lp1ea_offer:
            verified_offers.append(c1lp1ea_offer)
        else:
            # Jeśli C1LP1EA było wcześniej dostępne, oznacz jako niedostępne (żeby zaalarmować przy powrocie)
            if "C1LP1EA|HP Store" in seen:
                seen["C1LP1EA|HP Store"]["available"] = False

        for vt in verify_tasks:
            res = await vt
            if res is not None:
                verified_offers.append(res)

        await browser.close()

    # 3. Filtrowanie JUŻ ZGŁOSZONYCH (deduplikacja po MPN + sklep)
    best_by_key: Dict[str, VerifiedOffer] = {}
    for offer in verified_offers:
        if offer.dedup_key not in best_by_key or offer.final_price < best_by_key[offer.dedup_key].final_price:
            best_by_key[offer.dedup_key] = offer

    new_offers: List[VerifiedOffer] = []
    for offer in best_by_key.values():
        if should_notify(offer, seen):
            new_offers.append(offer)

    # 4. Cisza przy braku nowych okazji; powiadomienie TYLKO gdy jest nowa okazja
    if new_offers:
        await send_ntfy_notification(new_offers)
        for o in new_offers:
            seen[o.dedup_key] = {
                "timestamp": now_str,
                "title": o.title,
                "mpn": o.mpn,
                "store": o.store,
                "price": o.final_price,
                "available": True,
                "url": o.url,
            }
        save_seen(seen)
        print(f"Wysłano powiadomienie dla {len(new_offers)} nowych okazji.")
    else:
        # Zapisz stan jedynie jeśli zmieniła się dostępność C1LP1EA
        if seen != load_seen():
            save_seen(seen)
        print("Brak nowych okazji (brak powiadomienia).")


if __name__ == "__main__":
    asyncio.run(run())

import asyncio
import hashlib
import json
import os
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from patchright.async_api import BrowserContext, Page, Route, async_playwright

# =============================================================================
# KONFIGURACJA I STAŁE
# =============================================================================

SEEN_FILE = Path("seen_offers.json")
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
NTFY_BASE_URL = "https://ntfy.sh"
WARSAW_TZ = timezone(timedelta(hours=1))  # grudzień = CET (UTC+1)

STATS_OK: Counter = Counter()
STATS_BLOCKED: Counter = Counter()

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

STORE_ALIASES: Dict[str, str] = {
    "x-kom": "x-kom",
    "xkom": "x-kom",
    "media expert": "Media Expert",
    "mediaexpert": "Media Expert",
    "rtv euro agd": "RTV Euro AGD",
    "euro.com.pl": "RTV Euro AGD",
    "komputronik": "Komputronik",
    "morele": "Morele",
    "mediamarkt": "MediaMarkt",
    "media markt": "MediaMarkt",
    "neonet": "Neonet",
    "delkom": "Delkom",
    "avans": "Avans",
    "hp store": "HP Store",
    "hp.com": "HP Store",
    "sklep hp": "HP Store",
    "elenovo": "eLenovo",
    "lenovo": "Lenovo Store",
    "allegro": "Allegro",
    "asus": "ASUS Store",
    "msi": "MSI Store",
    "acer": "Acer Store",
    "dell": "Dell Store",
    "gigabyte": "Gigabyte Store",
    "dream machines": "Dream Machines",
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

BLACKLISTED_MPNS = {"NH.QZWEP.001"}

MPN_STOPWORDS = {
    "RTX5070",
    "RTX5080",
    "RTX5090",
    "GEFORCE",
    "WINDOWS",
    "LPDDR5X",
    "FULLHD",
    "WUXGA",
    "WQXGA",
    "5600MHZ",
    "6400MHZ",
    "4800MHZ",
    "1000GB",
    "2000GB",
    "1024GB",
    "300NITS",
    "500NITS",
    "WIN11HP",
    "WIN11PR",
    "USB32G2",
    "HDMI21",
    "WIFI6E",
}

BAD_URL_SUBSTRINGS = (
    "/karty-graficzne",
    "/podzespoly-komputerowe",
    "/komputery-stacjonarne",
    "/komputery-pc",
    "/zestawy-komputerowe",
    "/monitory",
    "/procesory",
    "/plyty-glowne",
    "/pamieci-ram",
    "/dyski-",
    "/zasilacze",
    "/obudowy",
    "/chlodzenie",
    "/akcesoria",
    "/model_",
    "/szukaj",
    "/search",
    "/wyszukiwarka",
    "/kategoria/",
    "/category/",
    "/filtry",
    "/porownanie",
    "/regulamin",
    "/pomoc",
    "/poradnik",
    "/blog/",
    "/sklepy",
    "/kontakt",
    "/koszyk",
    "/logowanie",
    "/konto",
    "x-kom.pl/g-",
    "x-kom.pl/c/",
    "morele.net/kategoria/",
    "allegro.pl/kategoria/",
    "komputronik.pl/category/",
    "komputronik.pl/search/",
    "mediamarkt.pl/pl/category/",
    "euro.com.pl/outlet-laptopy-i-netbooki.bhtml",
    "euro.com.pl/laptopy-i-netbooki.bhtml",
)

STRONG_LAPTOP_HINTS = (
    "laptop",
    "notebook",
    "ultrabook",
    "omen",
    "legion",
    "loq",
    "victus",
    "zephyrus",
    "scar",
    "predator",
    "helios",
    "nitro",
    "alienware",
    "katana",
    "vector",
    "raider",
    "stealth",
    "titan",
    "crosshair",
    "pulse",
    "blade",
    "dream machines",
    "hyperbook",
    "thinkpad",
    "ideapad",
    "gigabyte a16",
    "rog strix",
    "tuf gaming",
    "aorus master",
    "aorus 16",
    "aorus 17",
    "aero 16",
)

LAPTOP_BRANDS = (
    "hp ",
    "lenovo ",
    "asus ",
    "msi ",
    "acer ",
    "dell ",
    "gigabyte ",
    "razer ",
)

DESKTOP_ONLY_HINTS = (
    "karta graficzna",
    "karty graficzne",
    "komputer stacjonarny",
    "komputer gamingowy",
    "komputer pc",
    "zestaw komputerowy",
    "desktop",
    "ventus",
    "gaming trio",
    "suprim",
    "windforce",
    "vanguard",
    "shadow 3x",
    "prime rtx",
    "dual rtx",
    "tuf-rtx",
    "rog-strix-rtx",
    "palit",
    "gainward",
    "zotac",
    "inno3d",
    "pny ",
    "kfa2",
    "obudowa komputerowa",
    "zasilacz komputerowy",
    "płyta główna",
    "chłodzenie wodne",
    "chłodzenie cpu",
)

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

PEPPER_RSS_URLS: List[str] = [
    "https://www.pepper.pl/rss/grupa/laptopy",
    "https://www.pepper.pl/rss/wszystkie",
    "https://www.pepper.pl/rss/hot",
]

CENEO_WATCH_URLS: List[str] = [
    "https://www.ceneo.pl/szukaj-DXHG4EECC4SD",
    "https://www.ceneo.pl/szukaj-DYHG5EECC4SD",
    "https://www.ceneo.pl/szukaj-CB8Z3EA",
    "https://www.ceneo.pl/szukaj-83LU0000PB",
    "https://www.ceneo.pl/szukaj-rtx+5070+ti+32gb+laptop;0112-0.htm",
    "https://www.ceneo.pl/szukaj-rtx+5080+32gb+laptop;0112-0.htm",
]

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
# FUNKCJE POMOCNICZE (WALIDACJA URL, CENY, SPECYFIKACJE)
# =============================================================================

def clean_ws(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ").replace("\u202f", " ")).strip()


def extract_domain(url: str) -> str:
    try:
        return urlparse(url).netloc.lower().removeprefix("www.")
    except Exception:
        return "unknown"


def detect_store_from_url(url: str) -> Optional[str]:
    host = extract_domain(url)
    for domain, name in TRUSTED_DOMAINS.items():
        if host == domain or host.endswith("." + domain):
            return name
    return None


def detect_store_from_text(text: str) -> Optional[str]:
    low = clean_ws(text).lower()
    for alias, canonical in STORE_ALIASES.items():
        if alias in low:
            return canonical
    return None


def is_bad_url(url: str) -> bool:
    low = (url or "").lower()
    return any(bad in low for bad in BAD_URL_SUBSTRINGS)


def is_likely_product_url(url: str) -> bool:
    if not url or is_bad_url(url):
        return False
    try:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        path = parsed.path.lower()
    except Exception:
        return False

    segs = [s for s in path.split("/") if s]

    if "ceneo.pl" in host:
        return "/click/" in path
    if host.endswith("x-kom.pl") or host.endswith("delkom.pl"):
        return "/p/" in path
    if host.endswith("allegro.pl"):
        return "/oferta/" in path
    if host.endswith("mediamarkt.pl") or host.endswith("komputronik.pl"):
        return "/product/" in path
    if host.endswith("morele.net"):
        return bool(re.search(r"-\d+/?$", path))
    if host.endswith("mediaexpert.pl") or host.endswith("avans.pl"):
        return (
            ("/laptopy/" in path or "/laptopy-i-ultrabooki/" in path or "/outlet/laptop" in path)
            and not path.rstrip("/").endswith(("/laptopy", "/laptopy-i-ultrabooki"))
        )
    if host.endswith("euro.com.pl"):
        return path.endswith(".bhtml") and "!" not in path and "," not in path and len(segs) >= 2
    if host.endswith("neonet.pl"):
        return path.endswith(".html") and len(segs) >= 2
    if host.endswith("hp.com"):
        return "/products/laptops/" in path

    return len(path.strip("/")) >= 10


def looks_like_laptop_title(title: str) -> bool:
    low = clean_ws(title).lower()
    if len(low) < 18:
        return False
    if any(bad in low for bad in DESKTOP_ONLY_HINTS):
        return False
    if any(hint in low for hint in STRONG_LAPTOP_HINTS):
        return True
    has_brand = any(b in low for b in LAPTOP_BRANDS)
    has_laptop_spec = bool(
        re.search(
            r'(14|15\.6|16|17\.3|18)(?:"|”|\s*cal)|oled|mini-led|240\s*hz|165\s*hz|144\s*hz|'
            r'ultra\s*[79]|ryzen\s*[79]|i[79]-\d|1\s*tb|2\s*tb|ssd',
            low,
        )
    )
    return has_brand and has_laptop_spec


def is_non_laptop(text: str, url: str = "") -> bool:
    if url and is_bad_url(url):
        return True
    low = clean_ws(text).lower()
    hard_starts = (
        "karta graficzna",
        "karty graficzne",
        "komputer stacjonarny",
        "komputer gamingowy",
        "komputer pc",
        "zestaw komputerowy",
        "desktop",
        "obudowa",
        "zasilacz",
        "płyta główna",
        "procesor ",
        "monitor ",
        "dysk ssd ",
        "chłodzenie ",
    )
    if any(low.startswith(b) for b in hard_starts):
        return True
    if any(hint in low for hint in STRONG_LAPTOP_HINTS):
        return False
    return any(bad in low for bad in DESKTOP_ONLY_HINTS)


def parse_all_prices(text: str, require_currency: bool = True) -> List[float]:
    if not text:
        return []
    s = clean_ws(text)
    if require_currency:
        pattern = r"(?<!\d)(\d{1,2}[\s.]?\d{3}(?:[,.]\d{2})?)\s*(?:zł|pln|,-)"
    else:
        pattern = r"(?<!\d)(\d{1,2}[\s.]?\d{3}(?:[,.]\d{2})?)(?!\d)"
    matches = re.findall(pattern, s, re.I)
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


def parse_price(text: str, require_currency: bool = True) -> Optional[float]:
    prices = parse_all_prices(text, require_currency=require_currency)
    return prices[0] if prices else None


def has_disqualified_gpu_in_title(title: str) -> bool:
    low = clean_ws(title).lower()
    return bool(
        re.search(
            r"\b(rtx\s*(?:2050|3050|3060|3070|3080|4050|4060|4070|4080|4090|5050|5060)|radeon\s*rx|intel\s*arc)\b",
            low,
        )
    )


def detect_gpu_strict(title: str, spec_text: str) -> Tuple[str, int]:
    tlow = clean_ws(title).lower()
    slow = clean_ws(spec_text).lower()

    if has_disqualified_gpu_in_title(tlow):
        return ("", 0)

    if re.search(r"rtx\s*5090", tlow):
        return ("RTX 5090", 24)
    if re.search(r"rtx\s*5080", tlow):
        return ("RTX 5080", 16)
    if re.search(r"rtx\s*5070\s*ti", tlow):
        return ("RTX 5070 Ti", 12)

    if re.search(r"rtx\s*5070\b", tlow):
        combined = f"{tlow} {slow[:4000]}"
        has_12gb = bool(
            re.search(r"rtx\s*5070[^.,;\n]{0,35}12\s*gb", combined)
            or re.search(r"12\s*gb\s*(?:gddr7|gddr6|vram)", combined)
            or re.search(r"pamięć\s+karty\s+graficznej[^\d]{0,15}12\s*gb", combined)
        )
        has_8gb = bool(
            re.search(r"rtx\s*5070[^.,;\n]{0,35}8\s*gb", combined)
            or re.search(r"8\s*gb\s*(?:gddr7|gddr6|vram)", combined)
            or re.search(r"pamięć\s+karty\s+graficznej[^\d]{0,15}8\s*gb", combined)
        )
        if has_12gb and not has_8gb:
            return ("RTX 5070 12 GB", 12)
        return ("", 0)

    m = re.search(
        r"(?:karta\s+graficzna|układ\s+graficzny|gpu)[^.,;\n]{0,45}(rtx\s*5090|rtx\s*5080|rtx\s*5070\s*ti|rtx\s*5070\b)",
        slow[:5000],
    )
    if not m:
        return ("", 0)
    matched = m.group(1)
    if "5090" in matched:
        return ("RTX 5090", 24)
    if "5080" in matched:
        return ("RTX 5080", 16)
    if "ti" in matched:
        return ("RTX 5070 Ti", 12)
    return ("", 0)


def strip_vram_mentions(text: str) -> str:
    low = clean_ws(text).lower()
    low = re.sub(r"rtx\s*50(?:70(?:\s*ti)?|80|90)[^/,\n]{0,15}\b(?:8|12|16|24)\s*gb\b", "rtx", low)
    low = re.sub(r"\b(?:8|12|16|24)\s*gb\s*(?:gddr\d\w*|vram)\b", "", low)
    low = re.sub(r"pamięć\s+karty\s+graficznej[^\n.;]{0,30}", "", low)
    return low


def detect_ram_gb(title: str, spec_text: str) -> int:
    tclean = strip_vram_mentions(title)

    title_ram = re.findall(
        r"(?<!\d)(8|16|24|32|48|64|96|128)\s*gb(?:\s*(?:ram|ddr5|lpddr5x?|so-dimm))?(?![\s-]*(?:ssd|nvme|emmc))",
        tclean,
    )
    if title_ram:
        return int(title_ram[0])

    sclean = strip_vram_mentions(spec_text[:6000])
    sclean = re.sub(
        r"(?:maksymalna|max\.?)\s+(?:obsługiwana\s+)?(?:ilość\s+)?(?:pamię[ćc]i?|ram)[^\n.;]{0,45}",
        "",
        sclean,
    )
    sclean = re.sub(r"(?:rozbudow[ayę]|obsługuje\s+do|możliwość\s+rozbudowy)[^\n.;]{0,45}", "", sclean)

    labeled = re.search(
        r"(?:zainstalowana\s+)?(?:pamięć\s+ram|pamięć\s+operacyjna|wielkość\s+pamięci\s+ram|ram\s*:)[^\d]{0,20}(8|16|24|32|48|64|96|128)\s*gb",
        sclean,
    )
    if labeled:
        return int(labeled.group(1))

    ddr = re.search(r"(?<!\d)(8|16|24|32|48|64|96|128)\s*gb\s*(?:ram|ddr5|lpddr5x?|so-dimm)", sclean)
    if ddr:
        return int(ddr.group(1))

    slash = re.search(
        r"[/\s|](8|16|24|32|48|64|96|128)\s*gb[/\s|](?:512|1000|1024|1\s*tb|2\s*tb|4\s*tb)",
        sclean,
    )
    if slash:
        return int(slash.group(1))

    return 0


def detect_ssd(text: str) -> str:
    low = clean_ws(text).lower()
    m = re.search(
        r"(?:ssd|dysk|nvme)?[^\d]{0,12}(512\s*gb|1\s*tb|2\s*tb|4\s*tb|1000\s*gb|1024\s*gb|2000\s*gb)",
        low,
    )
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
    m = re.search(r'(14|15\.6|16|17\.3|18)(?:[,.]\d)?\s*(?:"|”|cali|cala|\'\')', low)
    size = f'{m.group(1)}"' if m else ""
    panel = (
        "OLED"
        if "oled" in low
        else ("Mini-LED" if "mini-led" in low or "miniled" in low else ("IPS" if "ips" in low else ""))
    )
    hz_m = re.search(r"(144|165|240|300|360)\s*hz", low)
    hz = f"{hz_m.group(1)} Hz" if hz_m else ""
    parts = [p for p in (size, panel, hz) if p]
    return " ".join(parts) if parts else "brak danych"


def is_valid_mpn(code: str) -> bool:
    c = (code or "").upper().strip(".-_")
    if len(c) < 6 or len(c) > 22:
        return False
    if not (any(ch.isdigit() for ch in c) and any(ch.isalpha() for ch in c)):
        return False
    if c in MPN_STOPWORDS:
        return False
    if re.search(r"(MHZ|NITS|GDDR|DDR5|HDMI|USB|WIFI|FULLHD|OLED|WUXGA|WQXGA)", c):
        return False
    return True


def detect_mpn(title: str, spec_text: str, url: str = "") -> str:
    header_scope = f"{title} {url}"
    labeled_scope = f"{title} {spec_text[:6000]}"

    watch_m = re.search(
        r"\b(C1LP1EA|CB8Z3EA|DXHG4EECC4SD|DYHG5EECC4SD|AA16-7802|83LU0000PB)\b",
        f"{header_scope} {spec_text[:4000]}",
        re.I,
    )
    if watch_m:
        return watch_m.group(1).upper()

    labeled_m = re.search(
        r"(?:kod\s+producenta|symbol\s+producenta|numer\s+katalogowy\s+producenta|mpn|part\s+number)[^A-Z0-9]{1,15}([A-Z0-9][A-Z0-9._-]{5,20})",
        labeled_scope,
        re.I,
    )
    if labeled_m and is_valid_mpn(labeled_m.group(1)):
        return labeled_m.group(1).upper().strip(".-_")

    strict_patterns = [
        r"\b(D[XY][A-Z0-9]{10})\b",
        r"\b(83[A-Z0-9]{8})\b",
        r"\b(NH\.[A-Z0-9]{5}\.\d{3})\b",
        r"\b(AA\d{2}-\d{4})\b",
        r"\b([A-Z0-9]{3,6}-\d{3}PL)\b",
        r"\b(G\d{3}[A-Z]{2,3}-[A-Z0-9]{4,8})\b",
        r"\b([A-Z0-9]{7})#AKD\b",
    ]
    for pat in strict_patterns:
        m = re.search(pat, header_scope, re.I)
        if m and is_valid_mpn(m.group(1)):
            return m.group(1).upper().strip(".-_")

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
    return bool(
        re.search(
            r"\b(qwertz|układ\s+klawiatury[:\s]*(?:de|niemiecki|azerty|fr|uk)|klawiatura\s+(?:niemiecka|qwertz|azerty))",
            low,
        )
    )


def extract_main_product_soup(html: str) -> Tuple[str, BeautifulSoup, str]:
    soup = BeautifulSoup(html, "lxml")
    h1 = soup.find("h1")
    h1_text = clean_ws(h1.get_text(" ")) if h1 else ""

    for tag in soup.select(
        "header, nav, footer, aside, script, style, noscript, "
        "[class*='sidebar'], [class*='filter'], [class*='recommend'], "
        "[class*='similar'], [class*='cross-sell'], [class*='upsell'], [class*='menu']"
    ):
        tag.decompose()

    container = soup.find("main") or soup.body or soup
    main_text = clean_ws(container.get_text(" "))
    return h1_text, container, main_text


# =============================================================================
# PRZEGLĄDARKA PATCHRIGHT (COOKIES, BLOKADA MEDIÓW, POBIERANIE, JSON-LD)
# =============================================================================

async def block_heavy_assets(route: Route) -> None:
    if route.request.resource_type in ("image", "media"):
        await route.abort()
    else:
        await route.continue_()


async def dismiss_cookies(page: Page) -> None:
    for label in COOKIE_REJECT_PATTERNS:
        try:
            btn = page.get_by_role("button", name=re.compile(label, re.I)).first
            if await btn.is_visible(timeout=350):
                await btn.click(timeout=900)
                await page.wait_for_timeout(250)
                return
        except Exception:
            continue


async def fetch_page_content(
    ctx: BrowserContext, url: str, scroll: bool = True, wait_ms: int = 2000
) -> Tuple[str, str, str, bool]:
    domain = extract_domain(url)
    page = await ctx.new_page()
    try:
        resp = await page.goto(url, wait_until="domcontentloaded", timeout=22000)
        await page.wait_for_timeout(wait_ms)
        await dismiss_cookies(page)
        if scroll:
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight * 0.5)")
            await page.wait_for_timeout(600)
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await page.wait_for_timeout(600)
        final_url = page.url
        html = await page.content()
        title = await page.title()
        status = resp.status if resp else 0
        blocked = status in (403, 429, 503) or is_waf_blocked(html, title)
        if blocked:
            STATS_BLOCKED[domain] += 1
        else:
            STATS_OK[domain] += 1
        visible_text = await page.inner_text("body") if not blocked else ""
        return final_url, html, clean_ws(visible_text), blocked
    except Exception:
        STATS_BLOCKED[domain] += 1
        return url, "", "", True
    finally:
        await page.close()


async def fetch_rss_xml(ctx: BrowserContext, url: str) -> str:
    """Pobiera kanał RSS najpierw lekkim HTTP, a w razie blokady przez Patchright."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/134.0.0.0 Safari/537.36"
        ),
        "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
        "Accept-Language": "pl-PL,pl;q=0.9,en-US;q=0.8",
    }
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 200 and "<item" in resp.text:
                STATS_OK["pepper.pl(rss)"] += 1
                return resp.text
    except Exception:
        pass

    page = await ctx.new_page()
    try:
        resp = await page.goto(url, wait_until="domcontentloaded", timeout=20000)
        if resp and resp.status == 200:
            raw = await resp.text()
            if "<item" in raw:
                STATS_OK["pepper.pl(rss)"] += 1
                return raw
        STATS_BLOCKED["pepper.pl(rss)"] += 1
        return ""
    except Exception:
        STATS_BLOCKED["pepper.pl(rss)"] += 1
        return ""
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
# SKANERY ŹRÓDEŁ
# =============================================================================

async def scrape_listing_page(
    ctx: BrowserContext, url: str, store: str, is_outlet: bool
) -> List[RawCandidate]:
    final_url, html, _, blocked = await fetch_page_content(ctx, url, scroll=True, wait_ms=2000)
    if blocked or not html:
        return []

    soup = BeautifulSoup(html, "lxml")
    for tag in soup.select("header, nav, footer, aside, [class*='filter'], [class*='sidebar']"):
        tag.decompose()

    found: List[RawCandidate] = []
    seen_urls: Set[str] = set()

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

    watch_regex = re.compile(
        r"(rtx\s*50(?:70|80|90)|c1lp1ea|dxhg4eecc4sd|dyhg5eecc4sd|cb8z3ea|aa16-7802|16iax10h)",
        re.I,
    )

    for card in cards:
        card_text = clean_ws(card.get_text(" "))
        if not watch_regex.search(card_text):
            continue

        link_el = card.find("a", href=True)
        if not link_el or not link_el.get("href"):
            continue
        href = urljoin(final_url, link_el["href"]).split("#")[0]
        if href in seen_urls or not detect_store_from_url(href) or not is_likely_product_url(href):
            continue
        seen_urls.add(href)

        title = clean_ws(link_el.get("title") or link_el.get_text(" ") or card_text[:140])
        if len(title) < 18:
            title = card_text[:140]
        if is_non_laptop(title, href) or not looks_like_laptop_title(title):
            continue

        prices = parse_all_prices(card_text, require_currency=True)
        listed_price = min(prices) if prices else None
        regular_price = max(prices) if len(prices) >= 2 and max(prices) > min(prices) else None

        if store == "Neonet" and is_outlet:
            m_new = re.search(r"Nowy\s+([\d\s]+[,.]?\d{0,2}\s*(?:zł|pln))", card_text, re.I)
            if m_new:
                rp = parse_price(m_new.group(1), require_currency=True)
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
                is_outlet_hint=is_outlet or ("outlet" in title.lower()) or ("outlet" in href.lower()),
            )
        )

    return found


async def resolve_pepper_thread(ctx: BrowserContext, thread_url: str) -> Tuple[str, str, bool]:
    """Opcjonalnie pobiera link do sklepu i kupon z pojedynczego wątku Peppera."""
    _, html, text, blocked = await fetch_page_content(ctx, thread_url, scroll=False, wait_ms=1500)
    if blocked or not html:
        return thread_url, "", False

    low = text.lower()
    if "wygasł" in low or "zakończon" in low or "ta okazja wygasła" in low:
        return thread_url, "", True

    soup = BeautifulSoup(html, "lxml")
    coupon = ""
    coupon_el = soup.select_one("input[value], [class*='voucher']")
    if coupon_el:
        val = clean_ws(coupon_el.get("value") or coupon_el.get_text(" "))
        if 3 <= len(val) <= 32 and " " not in val:
            coupon = val

    visit_a = soup.select_one("a[href*='/visit/']")
    if not visit_a or not visit_a.get("href"):
        return thread_url, coupon, False

    visit_url = urljoin("https://www.pepper.pl", visit_a["href"])
    p = await ctx.new_page()
    resolved = thread_url
    try:
        await p.goto(visit_url, wait_until="domcontentloaded", timeout=15000)
        await p.wait_for_timeout(1000)
        if detect_store_from_url(p.url):
            resolved = p.url
    except Exception:
        pass
    finally:
        await p.close()

    return resolved, coupon, False


async def scrape_pepper_rss(ctx: BrowserContext) -> List[RawCandidate]:
    """Pobiera nowe okazje z lekkich kanałów RSS Peppera (omija blokady stron wyszukiwania)."""
    results: List[RawCandidate] = []
    seen_threads: Set[str] = set()
    watch_regex = re.compile(
        r"(rtx\s*50(?:70|80|90)|c1lp1ea|dxhg4eecc4sd|dyhg5eecc4sd|cb8z3ea|aa16-7802|omen\s*max|legion\s*pro)",
        re.I,
    )

    for rss_url in PEPPER_RSS_URLS:
        xml_text = await fetch_rss_xml(ctx, rss_url)
        if not xml_text:
            continue

        soup = BeautifulSoup(xml_text, "xml")
        for item in soup.find_all("item"):
            title = clean_ws(item.title.get_text(" ")) if item.title else ""
            link = clean_ws(item.link.get_text(" ")) if item.link else ""
            if not title or not link or link in seen_threads:
                continue

            desc_raw = item.description.get_text(" ") if item.description else ""
            desc_soup = BeautifulSoup(desc_raw, "lxml")
            desc_text = clean_ws(desc_soup.get_text(" "))

            merchant_tag = item.find(re.compile(r"merchant$", re.I))
            merchant_name = clean_ws(merchant_tag.get("name", "")) if merchant_tag else ""
            merchant_price_raw = clean_ws(merchant_tag.get("price", "")) if merchant_tag else ""

            combined = f"{title} {desc_text} {merchant_name} {merchant_price_raw}"
            if not watch_regex.search(combined):
                continue
            if "wygasł" in combined.lower() or "zakończon" in combined.lower():
                continue
            if is_non_laptop(title) or not looks_like_laptop_title(title):
                continue

            seen_threads.add(link)

            fresh_24h = True
            pub_el = item.find("pubDate")
            if pub_el and pub_el.get_text(strip=True):
                try:
                    dt = parsedate_to_datetime(pub_el.get_text(strip=True))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=WARSAW_TZ)
                    fresh_24h = (datetime.now(timezone.utc) - dt.astimezone(timezone.utc)) <= timedelta(hours=24)
                except Exception:
                    fresh_24h = True

            listed_price = parse_price(merchant_price_raw, require_currency=False)
            if not listed_price:
                listed_price = parse_price(f"{title} {desc_text}", require_currency=True)

            resolved_url, coupon, expired = await resolve_pepper_thread(ctx, link)
            if expired:
                continue

            if is_bad_url(resolved_url):
                resolved_url = link

            detected_store = (
                detect_store_from_url(resolved_url)
                or detect_store_from_text(merchant_name)
                or detect_store_from_text(f"{title} {desc_text}")
            )
            if not detected_store:
                continue

            results.append(
                RawCandidate(
                    title=title,
                    url=resolved_url,
                    store=detected_store,
                    snippet=f"{merchant_name} {merchant_price_raw} {desc_text}"[:600],
                    listed_price=listed_price,
                    coupon=coupon,
                    is_outlet_hint="outlet" in title.lower(),
                    from_pepper=True,
                    pepper_fresh_24h=fresh_24h,
                    pepper_url=link,
                )
            )

    return results


async def scrape_ceneo_listings(ctx: BrowserContext) -> List[RawCandidate]:
    results: List[RawCandidate] = []
    seen: Set[str] = set()
    for url in CENEO_WATCH_URLS:
        _, html, _, blocked = await fetch_page_content(ctx, url, scroll=True, wait_ms=1800)
        if blocked or not html:
            continue
        soup = BeautifulSoup(html, "lxml")
        for row in soup.select(".cat-prod-row, .product-offer, [data-pid]"):
            text = clean_ws(row.get_text(" "))
            a = row.select_one("a.go-to-product, a[href^='/']")
            if not a or not a.get("href"):
                continue
            row_title = clean_ws(a.get_text(" ")) or text[:120]
            if is_non_laptop(row_title):
                continue
            gpu, _ = detect_gpu_strict(row_title, text)
            mpn = detect_mpn(row_title, text)
            if not gpu and mpn == "NIEZNANY":
                continue
            price = parse_price(text, require_currency=True)
            if price and price > 10200:
                continue
            prod_url = urljoin("https://www.ceneo.pl", a["href"])
            if prod_url in seen:
                continue
            seen.add(prod_url)

            _, phtml, _, pblocked = await fetch_page_content(ctx, prod_url, scroll=False, wait_ms=1600)
            if pblocked or not phtml:
                continue
            psoup = BeautifulSoup(phtml, "lxml")
            h1 = psoup.find("h1")
            ptitle = clean_ws(h1.get_text(" ")) if h1 else (clean_ws(psoup.title.get_text(" ")) if psoup.title else row_title)
            if is_non_laptop(ptitle) or not looks_like_laptop_title(ptitle):
                continue
            for offer in psoup.select(".product-offer__container, li.product-offers__list__item"):
                otext = clean_ws(offer.get_text(" "))
                oprice = parse_price(otext, require_currency=True)
                if not oprice or oprice > 10200:
                    continue
                matched_store = detect_store_from_text(otext) or ""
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
        ctx, HP_OMEN_C1LP1EA_URL, scroll=False, wait_ms=2800
    )
    if blocked or not html:
        return None

    json_price: Optional[float] = None
    json_instock: Optional[bool] = None
    for p in extract_json_ld_products(html):
        offers = p.get("offers", {})
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        if offers.get("price"):
            try:
                val = float(str(offers["price"]).replace(",", "."))
                if 2500.0 <= val <= 35000.0:
                    json_price = val
            except ValueError:
                pass
        avail = str(offers.get("availability", "")).lower()
        if "instock" in avail:
            json_instock = True
        elif "outofstock" in avail or "discontinued" in avail or "preorder" in avail:
            json_instock = False

    low = text.lower()
    idx = low.find("ah0219nw")
    product_section = low[idx : idx + 2000] if idx != -1 else low[:3500]

    unavailable_markers = (
        "niedostępne",
        "niedostępny",
        "brak w magazynie",
        "powiadom mnie",
        "wyprzedany",
        "wyprzedane",
        "out of stock",
    )
    has_unavail = any(m in product_section for m in unavailable_markers)
    has_buy_btn = any(m in product_section for m in ("dodaj do koszyka", "kup teraz", "do koszyka"))

    if json_instock is False or has_unavail or not has_buy_btn:
        return None

    price = json_price or parse_price(product_section, require_currency=True) or 8699.0
    if price > 9500.0:
        return None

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
        low_3m_text=f"wyjątek C1LP1EA – powrót dostępności (w HP Student Store ok. {student_est:.0f} zł)",
        gpu_name="RTX 5070 Ti",
        vram_gb=12,
        tgp_w=140,
        tgp_label="140–175 W",
        ram_gb=32,
        ssd_label="1 TB",
        screen_label='16" OLED 240 Hz',
        psu_included="bez zasilacza" not in product_section,
        psu_note="nie (dolicz 199–399 zł)" if "bez zasilacza" in product_section else "tak",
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
# WERYFIKACJA KANDYDATA + HISTORIA CEN 3 MIESIĄCE (ZASADA 5)
# =============================================================================

async def check_3_month_price_history(
    ctx: BrowserContext, mpn: str
) -> Tuple[Optional[float], str]:
    best_price: Optional[float] = None
    best_desc = "historii cen nie udało się sprawdzić"

    if mpn in KNOWN_3M_LOWS:
        entry = KNOWN_3M_LOWS[mpn]
        best_price = float(entry["price"])
        best_desc = f"{best_price:.2f} zł ({entry['store']}, {entry['date']})"

    if mpn == "NIEZNANY":
        return best_price, best_desc

    ceneo_url = f"https://www.ceneo.pl/szukaj-{mpn}"
    _, chtml, _, cblocked = await fetch_page_content(ctx, ceneo_url, scroll=False, wait_ms=1600)
    if not cblocked and chtml:
        csoup = BeautifulSoup(chtml, "lxml")
        first_price = None
        for row in csoup.select(".cat-prod-row, .product-offer"):
            rtext = clean_ws(row.get_text(" "))
            if mpn.lower() in rtext.lower():
                p = parse_price(rtext, require_currency=True)
                if p and (first_price is None or p < first_price):
                    first_price = p
        if first_price is not None and (best_price is None or first_price < best_price):
            best_price = first_price
            best_desc = f"{first_price:.2f} zł (Ceneo, aktualne zestawienie)"

    return best_price, best_desc


async def verify_candidate(
    ctx: BrowserContext, cand: RawCandidate
) -> Optional[VerifiedOffer]:
    is_pepper_only = cand.from_pepper and extract_domain(cand.url) == "pepper.pl"

    if is_pepper_only:
        final_url, html, blocked = cand.url, "", True
    else:
        final_url, html, _, blocked = await fetch_page_content(
            ctx, cand.url, scroll=True, wait_ms=2000
        )

    if is_bad_url(final_url):
        return None
    if not is_likely_product_url(final_url) and not cand.from_pepper:
        return None

    verified_on_store = (not is_pepper_only) and (not blocked) and bool(html)

    # Nie alarmuj ze starych wątków Peppera, jeśli strona sklepu nie została zweryfikowana
    if cand.from_pepper and not verified_on_store and not cand.pepper_fresh_24h:
        return None

    store = detect_store_from_url(final_url) or cand.store
    if store not in TRUSTED_DOMAINS.values():
        return None

    h1_text = ""
    main_text = ""
    main_soup = None
    ld_name = ""
    ld_desc = ""
    json_price: Optional[float] = None
    json_instock: Optional[bool] = None
    json_mpn = ""
    ld_products: List[dict] = []

    if verified_on_store:
        h1_text, main_soup, main_text = extract_main_product_soup(html)
        ld_products = extract_json_ld_products(html)
        for p in ld_products:
            if p.get("name") and not ld_name:
                ld_name = clean_ws(str(p["name"]))
            if p.get("description") and not ld_desc:
                ld_desc = clean_ws(str(p["description"]))
            if p.get("mpn") and is_valid_mpn(str(p["mpn"])):
                json_mpn = str(p["mpn"]).strip().upper()
            elif p.get("sku") and not json_mpn and is_valid_mpn(str(p["sku"])):
                json_mpn = str(p["sku"]).strip().upper()
            offers = p.get("offers", {})
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            if offers.get("price"):
                try:
                    val = float(str(offers["price"]).replace(",", "."))
                    if 2500.0 <= val <= 35000.0:
                        json_price = val
                except ValueError:
                    pass
            avail = str(offers.get("availability", "")).lower()
            if "instock" in avail:
                json_instock = True
            elif "outofstock" in avail or "discontinued" in avail or "preorder" in avail:
                json_instock = False

        if not ld_products and not looks_like_laptop_title(h1_text):
            return None

    product_title = h1_text or ld_name or cand.title
    if is_non_laptop(product_title, final_url) or not looks_like_laptop_title(product_title):
        return None

    spec_text = (
        f"{product_title} {ld_name} {ld_desc} {main_text}"
        if verified_on_store
        else f"{cand.title} {cand.snippet}"
    )
    low = spec_text.lower()

    if has_foreign_keyboard(spec_text):
        return None

    # KRYTERIUM 1: GPU >= 12 GB VRAM
    gpu_name, vram_gb = detect_gpu_strict(f"{product_title} {ld_name} {cand.title}", spec_text)
    if not gpu_name or vram_gb < 12:
        return None

    mpn = json_mpn or detect_mpn(product_title, spec_text, final_url)
    if mpn in BLACKLISTED_MPNS:
        return None

    # C1LP1EA sprawdzane wyłącznie przez dedykowaną funkcję HP Store
    if mpn == "C1LP1EA" and store == "HP Store":
        return None

    # KRYTERIUM 4: RAM MINIMUM 32 GB
    ram_gb = detect_ram_gb(f"{product_title} {ld_name}", spec_text)
    if ram_gb < 32:
        return None

    # KRYTERIUM 3: Allegro Super Sprzedawca + stan + dostępność online
    if store == "Allegro" and verified_on_store:
        if "super sprzedawca" not in low:
            return None

    top_low = main_text[:3000].lower() if verified_on_store else low
    is_outlet = (
        cand.is_outlet_hint
        or ("outlet" in final_url.lower())
        or ("outlet" in product_title.lower())
    )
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
        if any(w in top_low for w in ("stan: używany", "stan: odnowiony", "refurbished", "powystawowy")):
            return None
        condition_label = "nowy"

    unavailable_markers = (
        "niedostępne",
        "produkt niedostępny",
        "chwilowo niedostępny",
        "towar niedostępny",
        "brak towaru",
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
        "wyprzedane",
        "brak w magazynie",
        "oferta zakończona",
    )
    if verified_on_store:
        if json_instock is False or any(m in top_low for m in unavailable_markers):
            return None
        has_cart = any(m in top_low for m in ("dodaj do koszyka", "do koszyka", "kup teraz", "zamów"))
        if not has_cart and json_instock is not True:
            return None

    base_price = json_price or cand.listed_price or parse_price(main_text[:2500], require_currency=True)
    if not base_price or base_price < 2500.0:
        return None

    no_psu = bool(re.search(r"(bez\s+zasilacza|brak\s+zasilacza|zasilacz\s+sprzedawany\s+oddzielnie)", low))
    psu_extra = 299.0 if no_psu else 0.0
    final_price = round(base_price + psu_extra, 2)

    omnibus_price: Optional[float] = None
    m_omni = re.search(
        r"najniższa\s+cena\s+z\s+(?:ostatnich\s+)?30\s+dni[^\d]{0,35}(\d{1,2}[\s.]?\d{3}(?:[,.]\d{2})?\s*(?:zł|pln))",
        top_low,
    )
    if m_omni:
        omnibus_price = parse_price(m_omni.group(1), require_currency=True)

    regular_price = cand.regular_price
    if verified_on_store and not regular_price and main_soup is not None:
        for sel in ("del", "s", "[class*='old-price']", "[class*='regular-price']", "[class*='price-before']"):
            el = main_soup.select_one(sel)
            if el:
                rp = parse_price(el.get_text(" "), require_currency=True)
                if rp and rp > base_price:
                    regular_price = rp
                    break
        if not regular_price and store == "Neonet" and is_outlet:
            m_neo = re.search(r"nowy\s+(\d{1,2}[\s.]?\d{3}(?:[,.]\d{2})?\s*(?:zł|pln))", top_low)
            if m_neo:
                regular_price = parse_price(m_neo.group(1), require_currency=True)

    discount_pct: Optional[float] = None
    if regular_price and regular_price > base_price:
        discount_pct = round((1.0 - base_price / regular_price) * 100.0, 1)

    exempt_rule5 = False
    if final_price > 10000.0:
        return None

    if mpn == "DXHG4EECC4SD":
        if "18672665854" in final_url and not verified_on_store:
            return None
        if store == "Media Expert" and final_price >= 7649.0 and not cand.pepper_fresh_24h:
            return None
        if final_price > 7700.0:
            return None
        exempt_rule5 = True

    if mpn == "DYHG5EECC4SD" and final_price > 8999.0:
        return None

    if mpn == "CB8Z3EA" and final_price > 7500.0:
        return None

    if "16iax10h" in low and gpu_name == "RTX 5070 Ti" and final_price > 7500.0:
        return None

    # KRYTERIUM 2: PROGI CENOWE I RABAT 40%
    if final_price <= 7500.0:
        pass
    elif mpn == "DXHG4EECC4SD" and final_price <= 7700.0:
        pass
    elif gpu_name in ("RTX 5080", "RTX 5090") and final_price <= 10000.0:
        pass
    elif gpu_name in ("RTX 5070 Ti", "RTX 5070 12 GB") and 7500.0 < final_price <= 10000.0:
        if not discount_pct or discount_pct < 40.0:
            return None
        if omnibus_price and omnibus_price < base_price * 1.15:
            return None
    else:
        return None

    # KRYTERIUM 5: BRAK NIŻSZEJ CENY W OSTATNICH 3 MIESIĄCACH
    low_3m_price, low_3m_text = await check_3_month_price_history(ctx, mpn)
    if not exempt_rule5 and low_3m_price is not None and low_3m_price < final_price:
        return None

    tgp_w, tgp_label = detect_tgp(spec_text, mpn, product_title)
    if tgp_w is not None and tgp_w <= 115:
        tgp_label = f"{tgp_label} (słabsza wersja)"

    ssd_label = detect_ssd(spec_text)
    screen_label = detect_screen(spec_text)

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
        verdict = "Wejdź od razu w link i potwierdź dostępność w koszyku, bo strona sklepu zablokowała automatyczny podgląd."
    else:
        verdict = "Warto rozważyć szybki zakup, szczególnie jeśli zależy Ci na tej konfiguracji w grudniu."

    key_id = mpn if mpn != "NIEZNANY" else hashlib.md5(final_url.encode()).hexdigest()[:10]
    dedup_key = f"{key_id}|{store}"

    return VerifiedOffer(
        title=product_title[:120],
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
        try:
            browser = await pw.chromium.launch(
                channel="chrome",
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )
        except Exception:
            browser = await pw.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )

        ctx = await browser.new_context(
            locale="pl-PL",
            timezone_id="Europe/Warsaw",
            viewport={"width": 1366, "height": 900},
        )
        await ctx.route("**/*", block_heavy_assets)

        sem = asyncio.Semaphore(4)

        async def run_safe(coro, default):
            async with sem:
                try:
                    return await coro
                except Exception:
                    return default

        c1lp1ea_task = asyncio.create_task(run_safe(check_hp_c1lp1ea_direct(ctx), None))
        outlet_tasks = [
            asyncio.create_task(run_safe(scrape_listing_page(ctx, u, s, True), []))
            for s, u in OUTLET_URLS
        ]
        store_tasks = [
            asyncio.create_task(run_safe(scrape_listing_page(ctx, u, s, False), []))
            for s, u in STORE_SEARCH_URLS
        ]
        pepper_task = asyncio.create_task(run_safe(scrape_pepper_rss(ctx), []))
        ceneo_task = asyncio.create_task(run_safe(scrape_ceneo_listings(ctx), []))

        c1lp1ea_offer = await c1lp1ea_task
        all_raw: List[RawCandidate] = []
        for t in outlet_tasks + store_tasks:
            all_raw.extend(await t)
        all_raw.extend(await pepper_task)
        all_raw.extend(await ceneo_task)

        unique_candidates: Dict[str, RawCandidate] = {}
        for c in all_raw:
            key = c.url.split("?")[0].rstrip("/")
            if key not in unique_candidates or c.from_pepper:
                unique_candidates[key] = c

        verify_tasks = [
            asyncio.create_task(run_safe(verify_candidate(ctx, cand), None))
            for cand in unique_candidates.values()
        ]
        verified_offers: List[VerifiedOffer] = []
        if c1lp1ea_offer:
            verified_offers.append(c1lp1ea_offer)
        elif "C1LP1EA|HP Store" in seen:
            seen["C1LP1EA|HP Store"]["available"] = False

        for vt in verify_tasks:
            res = await vt
            if res is not None:
                verified_offers.append(res)

        await browser.close()

    ok_summary = ", ".join(f"{k}({v})" for k, v in STATS_OK.most_common()) or "brak"
    blk_summary = ", ".join(f"{k}({v})" for k, v in STATS_BLOCKED.most_common()) or "brak"
    print(
        f"Skanowanie zakończone: {sum(STATS_OK.values())} stron otwartych, "
        f"{sum(STATS_BLOCKED.values())} zablokowanych, {len(unique_candidates)} kandydatów."
    )
    print(f"Otwarte domeny: {ok_summary}")
    print(f"Zablokowane domeny: {blk_summary}")

    best_by_key: Dict[str, VerifiedOffer] = {}
    for offer in verified_offers:
        if offer.dedup_key not in best_by_key or offer.final_price < best_by_key[offer.dedup_key].final_price:
            best_by_key[offer.dedup_key] = offer

    new_offers: List[VerifiedOffer] = []
    for offer in best_by_key.values():
        if should_notify(offer, seen):
            new_offers.append(offer)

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
        if seen != load_seen():
            save_seen(seen)
        print("Brak nowych okazji (brak powiadomienia).")


if __name__ == "__main__":
    asyncio.run(run())

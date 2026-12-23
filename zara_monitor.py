import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import httpx
from patchright.async_api import BrowserContext, async_playwright

STATE_FILE = Path("zara_state.json")
NTFY_TOPIC = (
    os.environ.get("ZARA_NTFY_TOPIC", "").strip()
    or os.environ.get("NTFY_TOPIC", "").strip()
)
NTFY_BASE_URL = "https://ntfy.sh"
WARSAW_TZ = ZoneInfo("Europe/Warsaw")

BUY_URL = (
    "https://www.zara.com/pl/pl/"
    "sukienka-halter-gorsetowa-z-b%C5%82yszczacymi-zdobieniami-p05063201.html"
    "?v1=558566671"
)

VARIANTS: List[Tuple[str, str]] = [
    (
        "A",
        "https://www.zara.com/pl/en/sparkly-halter-corset-dress-p05063201.html?v1=558566671&ajax=true",
    ),
    (
        "B",
        "https://www.zara.com/pl/pl/sukienka-halter-gorsetowa-z-b%C5%82yszczacymi-zdobieniami-p05063201.html?v1=558566671&ajax=true",
    ),
    (
        "C",
        "https://www.zara.com/pl/uk/%D0%BA%D0%BE%D1%80%D1%81%D0%B5%D1%82%D0%BD%D0%B0-%D1%81%D1%83%D0%BA%D0%BD%D1%8F-%D0%B7-%D0%BA%D0%BE%D0%BC%D1%96%D1%80%D0%BE%D0%BC-%D1%85%D0%B0%D0%BB%D1%8C%D1%82%D0%B5%D1%80-%D1%96-%D0%B1%D0%BB%D0%B8%D1%81%D0%BA%D1%96%D1%82%D0%BA%D0%B0%D0%BC%D0%B8-p05063201.html?v1=558566671&ajax=true",
    ),
]

TARGET_COLOR_ID = "713"
TARGET_SIZE_NAME = "S"
TARGET_SIZE_ID = "2"
TARGET_SKU = "558542941"
ALERT_STATUSES = {"in_stock", "low_on_stock"}

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/134.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "pl-PL,pl;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": BUY_URL,
}


def load_state() -> Dict[str, Any]:
    if not STATE_FILE.exists():
        return {}
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: Dict[str, Any]) -> None:
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def parse_last_modified(raw: Any) -> Optional[datetime]:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        ts = float(raw)
        if ts > 1e12:
            ts /= 1000.0
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        except Exception:
            return None
    s = str(raw).strip()
    if s.isdigit():
        return parse_last_modified(int(s))
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        pass
    try:
        dt = parsedate_to_datetime(s)
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def parse_zara_payload(data: Dict[str, Any], variant: str) -> Optional[Dict[str, Any]]:
    if not isinstance(data, dict):
        return None
    product = data.get("product")
    if not isinstance(product, dict):
        return None
    detail = product.get("detail")
    if not isinstance(detail, dict):
        return None
    colors = detail.get("colors")
    if not isinstance(colors, list):
        return None

    color_obj = None
    for c in colors:
        if isinstance(c, dict) and str(c.get("id", "")).strip() == TARGET_COLOR_ID:
            color_obj = c
            break
    if color_obj is None:
        return None

    sizes = color_obj.get("sizes")
    if not isinstance(sizes, list):
        return None

    size_obj = None
    for s in sizes:
        if isinstance(s, dict) and str(s.get("sku", "")).strip() == TARGET_SKU:
            size_obj = s
            break
    if size_obj is None:
        for s in sizes:
            if (
                isinstance(s, dict)
                and str(s.get("name", "")).strip().upper() == TARGET_SIZE_NAME
            ):
                size_obj = s
                break
    if size_obj is None:
        for s in sizes:
            if isinstance(s, dict) and str(s.get("id", "")).strip() == TARGET_SIZE_ID:
                size_obj = s
                break
    if size_obj is None:
        return None

    availability = str(size_obj.get("availability", "")).strip().lower()
    if not availability:
        return None

    price_raw = size_obj.get("price")
    if price_raw is None:
        price_raw = color_obj.get("price")
    price_pln: Optional[float] = None
    if isinstance(price_raw, (int, float)):
        price_pln = round(price_raw / 100.0, 2) if price_raw >= 1000 else float(price_raw)
    elif isinstance(price_raw, str) and price_raw.strip().isdigit():
        val = int(price_raw.strip())
        price_pln = round(val / 100.0, 2) if val >= 1000 else float(val)

    doc_info = data.get("docInfo") if isinstance(data.get("docInfo"), dict) else {}
    last_mod_raw = doc_info.get("lastModified")
    last_mod_dt = parse_last_modified(last_mod_raw)

    return {
        "variant": variant,
        "availability": availability,
        "price_pln": price_pln,
        "last_modified_raw": last_mod_raw,
        "last_modified_dt": last_mod_dt,
    }


async def fetch_via_httpx(url: str) -> Optional[Dict[str, Any]]:
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            resp = await client.get(url, headers=HTTP_HEADERS)
            if resp.status_code == 200:
                return resp.json()
    except Exception:
        pass
    return None


async def fetch_via_browser(
    ctx: BrowserContext, url: str, warmup_done: List[bool]
) -> Optional[Dict[str, Any]]:
    page = await ctx.new_page()
    try:
        if not warmup_done[0]:
            try:
                await page.goto(BUY_URL, wait_until="domcontentloaded", timeout=22000)
                await page.wait_for_timeout(2500)
                warmup_done[0] = True
            except Exception:
                pass

            raw_text = await page.evaluate(
                """async (targetUrl) => {
                    try {
                        const res = await fetch(targetUrl, {
                            credentials: 'include',
                            headers: { 'Accept': 'application/json, text/plain, */*' }
                        });
                        if (!res.ok) return null;
                        return await res.text();
                    } catch (e) {
                        return null;
                    }
                }""",
                url,
            )
            if raw_text:
                try:
                    return json.loads(raw_text)
                except Exception:
                    pass

        resp = await page.goto(url, wait_until="domcontentloaded", timeout=22000)
        await page.wait_for_timeout(1500)
        if resp and resp.status == 200:
            try:
                return await resp.json()
            except Exception:
                body = await page.inner_text("body")
                return json.loads(body)
    except Exception:
        pass
    finally:
        await page.close()
    return None


def is_fresh(result: Dict[str, Any], now_utc: datetime) -> bool:
    dt = result.get("last_modified_dt")
    if dt is None:
        return False
    return (now_utc - dt) <= timedelta(hours=2)


def format_price(price_pln: Optional[float]) -> str:
    if price_pln is None:
        return "219 zł"
    if abs(price_pln - round(price_pln)) < 0.005:
        return f"{int(round(price_pln))} zł"
    return f"{price_pln:.2f} zł".replace(".", ",")


async def send_ntfy_alert(result: Dict[str, Any], now_utc: datetime) -> None:
    if not NTFY_TOPIC:
        return

    price_str = format_price(result.get("price_pln"))
    availability = result["availability"]
    low_note = " (ostatnie sztuki)" if availability == "low_on_stock" else ""

    stale_note = ""
    dt = result.get("last_modified_dt")
    if dt is not None and (now_utc - dt) > timedelta(hours=2):
        pl_time = dt.astimezone(WARSAW_TZ).strftime("%d.%m %H:%M")
        stale_note = f" (stan z {pl_time})"

    title = f"Zara: rozmiar S DOSTĘPNY – {price_str}"
    body = (
        f"Zara: sukienka halter (beżowy róż) w rozmiarze S jest DOSTĘPNA{low_note}! "
        f"{price_str}{stale_note} – kup szybko: {BUY_URL}"
    )

    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            f"{NTFY_BASE_URL}/{NTFY_TOPIC}",
            content=body.encode("utf-8"),
            headers={
                "Title": title.encode("utf-8"),
                "Priority": "urgent",
                "Tags": "dress,rotating_light",
                "Click": BUY_URL,
            },
        )
        resp.raise_for_status()


async def run() -> None:
    state = load_state()
    if state.get("done"):
        print("Alert już zrealizowany i wyłączony (zara_state.json).")
        return

    now_utc = datetime.now(timezone.utc)
    results: List[Dict[str, Any]] = []
    warmup_done = [False]

    async with async_playwright() as pw:
        browser = None
        ctx = None

        async def get_ctx() -> BrowserContext:
            nonlocal browser, ctx
            if ctx is None:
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
            return ctx

        async def fetch_variant(code: str, url: str) -> Optional[Dict[str, Any]]:
            raw = await fetch_via_httpx(url)
            parsed = parse_zara_payload(raw, code) if raw else None
            if parsed is not None:
                return parsed
            bctx = await get_ctx()
            raw_b = await fetch_via_browser(bctx, url, warmup_done)
            return parse_zara_payload(raw_b, code) if raw_b else None

        # Krok 1: wariant A
        res_a = await fetch_variant(*VARIANTS[0])
        if res_a is not None:
            results.append(res_a)

        # Krok 2: jeśli A nie działa lub dane starsze niż 2 h -> pobierz B i C
        if res_a is None or not is_fresh(res_a, now_utc):
            for code, url in VARIANTS[1:]:
                res = await fetch_variant(code, url)
                if res is not None:
                    results.append(res)

        # Krok 3: jeśli żaden wariant nie zadziałał -> jeszcze jedna próba wariantu B w przeglądarce
        if not results:
            bctx = await get_ctx()
            raw_retry = await fetch_via_browser(bctx, VARIANTS[1][1], warmup_done)
            res_retry = parse_zara_payload(raw_retry, "B-retry") if raw_retry else None
            if res_retry is not None:
                results.append(res_retry)

        if browser is not None:
            await browser.close()

    if not results:
        print("Nie udało się odczytać danych z Zary (brak powiadomienia).")
        return

    # Wybierz wynik z najświeższym docInfo.lastModified (a jeśli któryś ma alert, preferuj najświeższy z alertem)
    def sort_key(r: Dict[str, Any]) -> Tuple[int, float]:
        dt = r.get("last_modified_dt")
        return (1 if dt else 0, dt.timestamp() if dt else 0.0)

    alert_results = [r for r in results if r["availability"] in ALERT_STATUSES]
    chosen = max(alert_results or results, key=sort_key)

    avail = chosen["availability"]
    price_str = format_price(chosen.get("price_pln"))
    lm_str = (
        chosen["last_modified_dt"].astimezone(WARSAW_TZ).strftime("%Y-%m-%d %H:%M")
        if chosen.get("last_modified_dt")
        else "brak"
    )

    if avail in ALERT_STATUSES:
        await send_ntfy_alert(chosen, now_utc)
        save_state(
            {
                "done": True,
                "notified_at": datetime.now(WARSAW_TZ).strftime("%Y-%m-%d %H:%M"),
                "variant": chosen["variant"],
                "availability": avail,
                "price": price_str,
                "last_modified": lm_str,
            }
        )
        print(
            f"ALERT WYSŁANY: rozmiar S dostępny ({avail}), {price_str}, "
            f"wariant {chosen['variant']} (lastModified: {lm_str}). Alert wyłączony."
        )
    else:
        print(
            f"Rozmiar S niedostępny ({avail}), {price_str}, "
            f"wariant {chosen['variant']} (lastModified: {lm_str}) – brak powiadomienia."
        )


if __name__ == "__main__":
    asyncio.run(run())

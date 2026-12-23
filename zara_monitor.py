import asyncio
import json
import os
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import httpx
from patchright.async_api import BrowserContext, async_playwright

try:
    from curl_cffi.requests import AsyncSession as CffiSession
except ImportError:
    CffiSession = None

STATE_FILE = Path("zara_state.json")
NTFY_TOPIC = (
    os.environ.get("ZARA_NTFY_TOPIC", "").strip()
    or os.environ.get("NTFY_TOPIC", "").strip()
)
NTFY_BASE_URL = "https://ntfy.sh"
WARSAW_TZ = ZoneInfo("Europe/Warsaw")

HOME_URL = "https://www.zara.com/pl/pl/"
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


def parse_zara_payload(data: Any, variant: str) -> Optional[Dict[str, Any]]:
    if not isinstance(data, dict):
        return None

    root = data
    if "product" not in root and isinstance(root.get("viewPayload"), dict):
        root = root["viewPayload"]

    product = root.get("product")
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

    doc_info = (
        root.get("docInfo")
        if isinstance(root.get("docInfo"), dict)
        else (data.get("docInfo") if isinstance(data.get("docInfo"), dict) else {})
    )
    last_mod_raw = doc_info.get("lastModified")
    last_mod_dt = parse_last_modified(last_mod_raw)

    return {
        "variant": variant,
        "availability": availability,
        "price_pln": price_pln,
        "last_modified_raw": last_mod_raw,
        "last_modified_dt": last_mod_dt,
    }


def extract_payload_from_html(html: str, variant: str) -> Optional[Dict[str, Any]]:
    if not html or TARGET_SKU not in html:
        return None
    for marker in ("window.zara.viewPayload = ", '"product":{"id":'):
        idx = html.find(marker)
        if idx == -1:
            continue
        start = html.find("{", idx)
        if start == -1:
            continue
        try:
            obj, _ = json.JSONDecoder().raw_decode(html[start:])
            parsed = parse_zara_payload(obj, variant)
            if parsed is not None:
                return parsed
        except Exception:
            continue

    m = re.search(
        r'"sku"\s*:\s*558542941[^}]{0,300}"availability"\s*:\s*"([^"]+)"',
        html,
    ) or re.search(
        r'"availability"\s*:\s*"([^"]+)"[^}]{0,300}"sku"\s*:\s*558542941',
        html,
    )
    if m:
        return {
            "variant": f"{variant}-html",
            "availability": m.group(1).strip().lower(),
            "price_pln": 219.0,
            "last_modified_raw": None,
            "last_modified_dt": None,
        }
    return None


async def fetch_via_cffi(
    session: Any, code: str, url: str, warmed: List[bool]
) -> Optional[Dict[str, Any]]:
    if session is None:
        return None
    try:
        if not warmed[0]:
            try:
                wresp = await session.get(HOME_URL, timeout=15)
                print(f"[cffi warmup] status={wresp.status_code}")
                warmed[0] = True
            except Exception as e:
                print(f"[cffi warmup] error={type(e).__name__}: {e}")

        resp = await session.get(url, headers=HTTP_HEADERS, timeout=18)
        ct = resp.headers.get("content-type", "")
        text = resp.text or ""
        print(f"[cffi {code}] status={resp.status_code} ct={ct[:40]} len={len(text)}")
        if resp.status_code != 200:
            return None
        try:
            data = resp.json()
            parsed = parse_zara_payload(data, f"{code}-cffi")
            if parsed is None:
                keys = list(data.keys())[:8] if isinstance(data, dict) else type(data).__name__
                print(f"[cffi {code}] JSON bez oczekiwanego SKU/koloru, klucze={keys}")
            return parsed
        except Exception:
            return extract_payload_from_html(text, f"{code}-cffi")
    except Exception as e:
        print(f"[cffi {code}] error={type(e).__name__}: {e}")
        return None


async def fetch_via_browser(
    ctx: BrowserContext, code: str, url: str, warmup_done: List[bool]
) -> Optional[Dict[str, Any]]:
    page = await ctx.new_page()
    captured: List[Dict[str, Any]] = []

    async def on_response(resp):
        try:
            if resp.status == 200 and (
                "p05063201" in resp.url or "availability" in resp.url
            ):
                ct = (resp.headers or {}).get("content-type", "")
                if "json" in ct:
                    data = await resp.json()
                    parsed = parse_zara_payload(data, f"{code}-xhr")
                    if parsed is not None:
                        captured.append(parsed)
        except Exception:
            pass

    page.on("response", on_response)

    try:
        if not warmup_done[0]:
            resp_buy = await page.goto(
                BUY_URL, wait_until="domcontentloaded", timeout=25000
            )
            await page.wait_for_timeout(4000)
            st = resp_buy.status if resp_buy else 0
            title = await page.title()
            html = await page.content()
            print(f"[browser warmup] status={st} title={title[:50]!r} len={len(html)}")
            warmup_done[0] = True

            if captured:
                return captured[-1]

            from_html = extract_payload_from_html(html, f"{code}-dom")
            if from_html is not None:
                return from_html

            vp = await page.evaluate(
                "() => (window.zara && window.zara.viewPayload) ? window.zara.viewPayload : null"
            )
            if vp:
                parsed_vp = parse_zara_payload(vp, f"{code}-viewPayload")
                if parsed_vp is not None:
                    return parsed_vp

        res_fetch = await page.evaluate(
            """async (targetUrl) => {
                try {
                    const res = await fetch(targetUrl, {
                        credentials: 'include',
                        headers: { 'Accept': 'application/json, text/plain, */*' }
                    });
                    const txt = await res.text();
                    return { status: res.status, text: txt };
                } catch (e) {
                    return { status: -1, text: String(e) };
                }
            }""",
            url,
        )
        print(
            f"[browser fetch {code}] status={res_fetch['status']} len={len(res_fetch['text'])}"
        )
        if res_fetch["status"] == 200:
            try:
                return parse_zara_payload(json.loads(res_fetch["text"]), f"{code}-browser")
            except Exception:
                return extract_payload_from_html(res_fetch["text"], f"{code}-browser")
    except Exception as e:
        print(f"[browser {code}] error={type(e).__name__}: {e}")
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
    cffi_warmed = [False]
    browser_warmed = [False]
    use_headless = not bool(os.environ.get("DISPLAY"))

    cffi_session = CffiSession(impersonate="chrome") if CffiSession else None

    async with async_playwright() as pw:
        browser = None
        ctx = None

        async def get_ctx() -> BrowserContext:
            nonlocal browser, ctx
            if ctx is None:
                launch_args = ["--no-sandbox", "--disable-dev-shm-usage"]
                try:
                    browser = await pw.chromium.launch(
                        channel="chrome", headless=use_headless, args=launch_args
                    )
                except Exception:
                    browser = await pw.chromium.launch(
                        headless=use_headless, args=launch_args
                    )
                ctx = await browser.new_context(
                    locale="pl-PL",
                    timezone_id="Europe/Warsaw",
                    viewport={"width": 1366, "height": 900},
                )
            return ctx

        async def fetch_variant(code: str, url: str) -> Optional[Dict[str, Any]]:
            res = await fetch_via_cffi(cffi_session, code, url, cffi_warmed)
            if res is not None:
                return res
            bctx = await get_ctx()
            return await fetch_via_browser(bctx, code, url, browser_warmed)

        try:
            # Krok 1: wariant A
            res_a = await fetch_variant(*VARIANTS[0])
            if res_a is not None:
                results.append(res_a)

            # Krok 2: jeśli A nie działa lub dane starsze niż 2 h -> B i C
            if res_a is None or not is_fresh(res_a, now_utc):
                for code, url in VARIANTS[1:]:
                    res = await fetch_variant(code, url)
                    if res is not None:
                        results.append(res)

            # Krok 3: jeszcze jedna próba wariantu B w przeglądarce
            if not results:
                bctx = await get_ctx()
                res_retry = await fetch_via_browser(
                    bctx, "B-retry", VARIANTS[1][1], browser_warmed
                )
                if res_retry is not None:
                    results.append(res_retry)
        finally:
            if cffi_session is not None:
                await cffi_session.close()
            if browser is not None:
                await browser.close()

    if not results:
        print("Nie udało się odczytać danych z Zary (brak powiadomienia).")
        return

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

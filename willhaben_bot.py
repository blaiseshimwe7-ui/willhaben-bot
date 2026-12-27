#!/usr/bin/env python3
"""
Willhaben Gratis-Moebel Watcher -> Telegram

Pollt eine oder mehrere Willhaben-Suchen, erkennt neue Anzeigen
und schickt sie per Telegram.

Schonender Betrieb:
  - stabile Browser-Identitaet pro Installation (UA wird in state.json gemerkt)
  - vollstaendiger Header-Satz inkl. Sec-Fetch und Referer
  - Warmup auf der Startseite, danach Cookie-Wiederverwendung
  - randomisierte Wartezeiten zwischen Abrufen und Durchlaeufen
  - harte Obergrenze an Abrufen pro Stunde
  - Ruhezeiten in der Nacht
  - Erkennung von Sperren (403/429/Captcha) mit exponentiellem Backoff

Benutzung:
    python willhaben_bot.py --get-chat-id
    python willhaben_bot.py --test-telegram
    python willhaben_bot.py --once -v
    python willhaben_bot.py
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

import requests

BASE = "https://www.willhaben.at"
HERE = Path(__file__).resolve().parent
CONFIG_PATH = Path(os.environ.get("WH_CONFIG", HERE / "config.json"))
STATE_PATH = Path(os.environ.get("WH_STATE", HERE / "state.json"))

FREE_WORDS = ("verschenk", "gratis", "kostenlos", "umsonst", "zu vergeben", "gratis abzugeben")

# Realistische, aktuelle Desktop-Browser. Pro Installation wird EINER
# ausgewuerfelt und in state.json gemerkt - ein echter Browser wechselt
# seinen User-Agent nicht bei jedem Aufruf, Rotation wirkt verdaechtiger.
USER_AGENTS = [
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
     "Chrome/131.0.0.0 Safari/537.36",
     '"Google Chrome";v="131", "Chromium";v="131", "Not?A_Brand";v="24"', '"Windows"'),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
     "Chrome/130.0.0.0 Safari/537.36",
     '"Google Chrome";v="130", "Chromium";v="130", "Not?A_Brand";v="24"', '"Windows"'),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
     "Chrome/131.0.0.0 Safari/537.36",
     '"Google Chrome";v="131", "Chromium";v="131", "Not?A_Brand";v="24"', '"macOS"'),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0",
     None, None),
]

BLOCK_MARKERS = (
    "datadome", "captcha-delivery", "geo.captcha", "zugriff verweigert",
    "access denied", "unusual traffic", "are you a human", "cf-browser-verification",
    "request unsuccessful", "incapsula",
)

DEFAULT_CONFIG: dict[str, Any] = {
    "telegram_bot_token": "",
    "telegram_chat_id": "",

    # --- Takt und Schonung ---
    "check_interval_minutes": 20,
    "jitter_percent": 35,
    "min_seconds_between_requests": 8,
    "max_seconds_between_requests": 25,
    "max_requests_per_hour": 30,
    "quiet_hours": [1, 6],
    "notify_on_block": True,

    # --- Filter ---
    "only_free": True,
    "max_price": 0,
    "notify_on_first_run": False,
    "max_messages_per_cycle": 15,
    "keywords_include": [],
    "keywords_exclude": [],
    "searches": [],
}

log = logging.getLogger("willhaben")


# ---------------------------------------------------------------- config / state

def load_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False), "utf-8")
        print(f"Config angelegt: {CONFIG_PATH}\nBitte Token, Chat-ID und Suchen eintragen.")
        sys.exit(1)
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(json.loads(CONFIG_PATH.read_text("utf-8-sig")))
    cfg["telegram_bot_token"] = os.environ.get("WH_TG_TOKEN", cfg["telegram_bot_token"])
    cfg["telegram_chat_id"] = os.environ.get("WH_TG_CHAT", cfg["telegram_chat_id"])
    if not cfg["searches"]:
        print("Keine Suchen in der Config. Bitte 'searches' fuellen.")
        sys.exit(1)
    return cfg


def load_state() -> dict[str, Any]:
    if STATE_PATH.exists():
        try:
            data = json.loads(STATE_PATH.read_text("utf-8-sig"))
            return {
                "seen": dict(data.get("seen", {})),
                "meta": dict(data.get("meta", {})),
            }
        except Exception:
            log.warning("state.json unlesbar, starte mit leerem Zustand")
    return {"seen": {}, "meta": {}}


def save_state(state: dict[str, Any]) -> None:
    cutoff = time.time() - 30 * 86400
    state["seen"] = {k: v for k, v in state["seen"].items() if v >= cutoff}
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=0), "utf-8")
    tmp.replace(STATE_PATH)


# ---------------------------------------------------------------- parsing

NEXT_DATA_RE = re.compile(r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S | re.I)
LINK_RE = re.compile(r'href="(/iad/[^"?#]*?/d/[^"?#]*?-(\d{6,}))[/"]', re.I)


def _attrs(ad: dict) -> dict[str, Any]:
    raw = ad.get("attributes")
    if isinstance(raw, dict):
        raw = raw.get("attribute")
    out: dict[str, Any] = {}
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict) or "name" not in item:
                continue
            vals = item.get("values", item.get("value"))
            if isinstance(vals, list):
                out[item["name"]] = vals[0] if len(vals) == 1 else vals
            else:
                out[item["name"]] = vals
    return out


def _first_str(*cands: Any) -> str:
    for c in cands:
        if isinstance(c, str) and c.strip():
            return c.strip()
        if isinstance(c, list) and c and isinstance(c[0], str):
            return c[0].strip()
    return ""


def _parse_price(*cands: Any) -> float | None:
    for c in cands:
        if c is None:
            continue
        if isinstance(c, (int, float)):
            return float(c)
        if isinstance(c, list):
            c = c[0] if c else None
        if not isinstance(c, str):
            continue
        s = c.strip()
        if not s:
            continue
        if any(w in s.lower() for w in FREE_WORDS):
            return 0.0
        s = re.sub(r"[^\d,.\-]", "", s.replace("€", "").replace("EUR", ""))
        if not s:
            continue
        if "," in s and "." in s:
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", ".")
        try:
            return float(s)
        except ValueError:
            continue
    return None


def _build_location(postcode: str, place: str, state: str) -> str:
    parts: list[str] = []
    for bit in (postcode, place, state):
        bit = (bit or "").strip(" ,")
        if not bit or any(bit in kept for kept in parts):
            continue
        parts = [kept for kept in parts if kept not in bit]
        parts.append(bit)
    return ", ".join(parts)


def normalize(ad: dict) -> dict[str, Any] | None:
    a = _attrs(ad)
    ad_id = ad.get("id") or a.get("AD_ID")
    if ad_id is None:
        return None
    ad_id = str(ad_id)
    if not ad_id.isdigit() or len(ad_id) < 5:
        return None
    title = _first_str(ad.get("description"), a.get("HEADING"), ad.get("heading"), ad.get("title"))
    if not title:
        return None
    price = _parse_price(a.get("PRICE"), a.get("PRICE_FOR_DISPLAY"), ad.get("price"))
    seo = _first_str(a.get("SEO_URL"), ad.get("seoUrl"))
    if seo:
        url = seo if seo.startswith("http") else f"{BASE}/iad/{seo.lstrip('/')}"
    else:
        url = f"{BASE}/iad/object?adId={ad_id}"
    return {
        "id": ad_id,
        "title": title,
        "price": price,
        "url": url,
        "location": _build_location(
            _first_str(a.get("POSTCODE")),
            _first_str(a.get("LOCATION"), a.get("DISTRICT")),
            _first_str(a.get("STATE")),
        ),
        "published": _first_str(a.get("PUBLISHED_String"), a.get("PUBLISHED")),
    }


def walk_ads(node: Any, depth: int = 0) -> Iterator[dict]:
    if depth > 14:
        return
    if isinstance(node, dict):
        if "id" in node and ("attributes" in node or "description" in node or "seoUrl" in node):
            n = normalize(node)
            if n:
                yield n
                return
        for v in node.values():
            yield from walk_ads(v, depth + 1)
    elif isinstance(node, list):
        for v in node:
            yield from walk_ads(v, depth + 1)


def ads_from_html(text: str) -> list[dict]:
    out, seen = [], set()
    for path, ad_id in LINK_RE.findall(text):
        if ad_id in seen:
            continue
        seen.add(ad_id)
        slug = path.rsplit("/", 1)[-1]
        title = re.sub(r"-\d{6,}$", "", slug).replace("-", " ").strip().capitalize()
        out.append({"id": ad_id, "title": title or f"Anzeige {ad_id}", "price": None,
                    "url": BASE + path, "location": "", "published": ""})
    return out


def extract_ads(text: str) -> list[dict]:
    m = NEXT_DATA_RE.search(text)
    if m:
        try:
            ads = {a["id"]: a for a in walk_ads(json.loads(m.group(1)))}
            if ads:
                return list(ads.values())
        except json.JSONDecodeError as e:
            log.warning("__NEXT_DATA__ nicht parsebar: %s", e)
    log.info("Fallback auf HTML-Link-Parsing")
    return ads_from_html(text)


# ---------------------------------------------------------------- filtering

def is_free(ad: dict, cfg: dict) -> bool:
    if not cfg["only_free"]:
        return True
    if ad["price"] is not None:
        return ad["price"] <= float(cfg["max_price"])
    return False


def matches_keywords(ad: dict, cfg: dict) -> bool:
    title = ad["title"].lower()
    if re.search(r"\b(?:reserviert\w*|vergeben|verkauft|abgeholt|nicht mehr verf[uü]gbar)\b", title):
        return False
    if any(k.lower() in title for k in cfg.get("keywords_exclude") or []):
        return False
    incl = [k.lower() for k in cfg.get("keywords_include") or []]
    return not incl or any(k in title for k in incl)


# ---------------------------------------------------------------- telegram

def tg_call(cfg: dict, method: str, **params) -> Any:
    token = cfg["telegram_bot_token"]
    if not token:
        raise RuntimeError("telegram_bot_token fehlt in der Config")
    r = requests.post(f"https://api.telegram.org/bot{token}/{method}", json=params, timeout=30)
    data = r.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram {method}: {data.get('description')}")
    return data["result"]


def esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def send(cfg: dict, text: str) -> None:
    result = tg_call(cfg, "sendMessage", chat_id=cfg["telegram_chat_id"], text=text,
                     parse_mode="HTML", disable_web_page_preview=False)
    if not result.get("message_id") or str(result["chat"]["id"]) != str(cfg["telegram_chat_id"]):
        raise RuntimeError("Versand an den eingestellten Chat nicht bestätigt")


def format_ad(ad: dict, search_name: str) -> str:
    if ad["price"] == 0:
        price = "GRATIS"
    elif ad["price"] is None:
        price = "Preis unbekannt"
    else:
        price = f"{ad['price']:.0f} EUR"
    lines = [f"<b>{esc(ad['title'])}</b>", price]
    if ad["location"]:
        lines.append(f"Ort: {esc(ad['location'])}")
    if ad["published"]:
        lines.append(f"Online: {esc(ad['published'])}")
    lines.append(f'<a href="{esc(ad["url"])}">Anzeige oeffnen</a>')
    lines.append(f"<i>{esc(search_name)}</i>")
    return "\n".join(lines)


# ---------------------------------------------------------------- fetcher

class Blocked(Exception):
    """Willhaben hat den Abruf abgewiesen."""


class Fetcher:
    """Abrufe mit Browser-Identitaet, Ratenbegrenzung und Backoff."""

    BACKOFF_STEPS = [5 * 60, 20 * 60, 60 * 60, 3 * 3600, 6 * 3600]

    def __init__(self, cfg: dict, state: dict) -> None:
        self.cfg = cfg
        self.meta = state["meta"]
        self.session = requests.Session()
        self.request_times: list[float] = []
        self.warm = False

        idx = self.meta.get("ua_index")
        if not isinstance(idx, int) or not 0 <= idx < len(USER_AGENTS):
            idx = random.randrange(len(USER_AGENTS))
            self.meta["ua_index"] = idx
        self.ua, self.ch_ua, self.ch_platform = USER_AGENTS[idx]
        log.debug("Browser-Identitaet: %s", self.ua[:60])

    # -- Zustand der Sperre -------------------------------------------------
    @property
    def blocked_until(self) -> float:
        return float(self.meta.get("blocked_until", 0) or 0)

    @property
    def strikes(self) -> int:
        return int(self.meta.get("strikes", 0) or 0)

    def note_block(self, retry_after: float | None = None) -> float:
        strikes = min(self.strikes + 1, len(self.BACKOFF_STEPS))
        wait = retry_after if retry_after else self.BACKOFF_STEPS[strikes - 1]
        wait *= random.uniform(1.0, 1.25)
        self.meta["strikes"] = strikes
        self.meta["blocked_until"] = time.time() + wait
        log.error("Abruf abgewiesen (Strike %d). Pause fuer %.0f Minuten.", strikes, wait / 60)
        return wait

    def note_success(self) -> None:
        if self.strikes:
            log.info("Abruf wieder erfolgreich, Strikes zurueckgesetzt")
        self.meta["strikes"] = 0
        self.meta["blocked_until"] = 0

    # -- Begrenzungen -------------------------------------------------------
    def in_quiet_hours(self) -> bool:
        qh = self.cfg.get("quiet_hours") or []
        if len(qh) != 2:
            return False
        start, end = int(qh[0]), int(qh[1])
        h = datetime.now().hour
        return start <= h < end if start <= end else (h >= start or h < end)

    def _respect_hourly_cap(self) -> None:
        cap = int(self.cfg["max_requests_per_hour"])
        now = time.time()
        self.request_times = [t for t in self.request_times if now - t < 3600]
        if len(self.request_times) >= cap:
            wait = 3600 - (now - self.request_times[0]) + 5
            log.warning("Stundenlimit (%d Abrufe) erreicht, warte %.0f Minuten", cap, wait / 60)
            time.sleep(wait)
            self.request_times = [t for t in self.request_times if time.time() - t < 3600]

    def _pause_between_requests(self) -> None:
        lo = float(self.cfg["min_seconds_between_requests"])
        hi = float(self.cfg["max_seconds_between_requests"])
        if hi > lo:
            time.sleep(random.uniform(lo, hi))

    # -- Header -------------------------------------------------------------
    def _headers(self, referer: str | None) -> dict[str, str]:
        h = {
            "User-Agent": self.ua,
            "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
                       "image/avif,image/webp,*/*;q=0.8"),
            "Accept-Language": "de-AT,de;q=0.9,en-US;q=0.5,en;q=0.4",
            "Accept-Encoding": "gzip, deflate, br",
            "Upgrade-Insecure-Requests": "1",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "same-origin" if referer else "none",
            "Sec-Fetch-User": "?1",
            "Connection": "keep-alive",
        }
        if self.ch_ua:
            h["sec-ch-ua"] = self.ch_ua
            h["sec-ch-ua-mobile"] = "?0"
            h["sec-ch-ua-platform"] = self.ch_platform or '"Windows"'
        if referer:
            h["Referer"] = referer
        return h

    # -- Abruf --------------------------------------------------------------
    def _looks_blocked(self, text: str) -> bool:
        head = text[:4000].lower()
        return any(m in head for m in BLOCK_MARKERS)

    def _get(self, url: str, referer: str | None) -> str:
        self._respect_hourly_cap()
        self.request_times.append(time.time())
        r = self.session.get(url, headers=self._headers(referer), timeout=30)

        if r.status_code in (403, 429, 503):
            ra = r.headers.get("Retry-After")
            self.note_block(float(ra) if ra and ra.isdigit() else None)
            raise Blocked(f"HTTP {r.status_code}")
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        if self._looks_blocked(r.text):
            self.note_block()
            raise Blocked("Bot-Pruefseite statt Inhalt")

        self.note_success()
        return r.text

    def warmup(self) -> None:
        """Einmal die Startseite holen, damit die Session echte Cookies hat."""
        if self.warm:
            return
        try:
            self._get(BASE + "/", None)
            log.debug("Warmup ok, %d Cookies", len(self.session.cookies))
        except Blocked:
            raise
        except Exception as e:
            log.warning("Warmup fehlgeschlagen (nicht kritisch): %s", e)
        self.warm = True
        self._pause_between_requests()

    def fetch_search(self, url: str) -> str | None:
        self.warmup()
        self._pause_between_requests()
        try:
            return self._get(url, BASE + "/")
        except Blocked:
            raise
        except requests.RequestException as e:
            log.error("Netzwerkfehler: %s", e)
            return None
        except Exception as e:
            log.error("Abruf fehlgeschlagen: %s", e)
            return None


# ---------------------------------------------------------------- main loop

def run_cycle(cfg: dict, state: dict, fetcher: Fetcher, first_run: bool) -> int:
    sent = 0
    searches_ok = 0
    inspected = set()
    attempted = set()
    failed = set()
    budget = int(cfg["max_messages_per_cycle"])
    seen = state["seen"]

    searches = list(cfg["searches"])
    random.shuffle(searches)  # kein gleichbleibendes Abrufmuster

    for search in searches:
        name, url = search.get("name", "Suche"), search["url"]
        text = fetcher.fetch_search(url)
        if text is None:
            continue
        ads = extract_ads(text)
        searches_ok += 1
        inspected.update(ad["id"] for ad in ads)
        log.info("%s: %d Anzeigen", name, len(ads))

        hits = [a for a in ads if a["id"] not in seen and a["id"] not in attempted
                and is_free(a, cfg) and matches_keywords(a, cfg)]
        for ad in reversed(hits):
            attempted.add(ad["id"])
            if first_run and not cfg["notify_on_first_run"]:
                seen[ad["id"]] = time.time()
                continue
            if sent >= budget:
                continue
            try:
                send(cfg, format_ad(ad, name))
                seen[ad["id"]] = time.time()
                sent += 1
                time.sleep(1.2)
            except Exception as e:
                failed.add(ad["id"])
                log.error("Senden fehlgeschlagen: %s", type(e).__name__)
        for ad in ads:
            if ad["id"] not in attempted:
                seen.setdefault(ad["id"], time.time())
    state["meta"]["last_run"] = {
        "at": int(time.time()), "searches": searches_ok, "inspected": len(inspected),
        "matched": len(attempted), "sent": sent, "failed": len(failed)
    }
    save_state(state)
    return sent


def main() -> None:
    p = argparse.ArgumentParser(description="Willhaben Gratis-Moebel -> Telegram")
    p.add_argument("--once", action="store_true", help="nur ein Durchlauf")
    p.add_argument("--test-telegram", action="store_true", help="Testnachricht senden")
    p.add_argument("--get-chat-id", action="store_true", help="Chat-ID aus getUpdates lesen")
    p.add_argument("--status", action="store_true", help="Zustand anzeigen und beenden")
    p.add_argument("--reset-block", action="store_true", help="Sperr-Backoff zuruecksetzen")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    cfg = load_config()
    state = load_state()

    if args.get_chat_id:
        updates = tg_call(cfg, "getUpdates")
        if not updates:
            print("Keine Updates. Schreib deinem Bot in Telegram zuerst /start.")
            return
        for u in updates:
            chat = (u.get("message") or u.get("channel_post") or {}).get("chat", {})
            if chat:
                print(f"chat_id = {chat.get('id')}   ({chat.get('type')}, "
                      f"{chat.get('title') or chat.get('username')})")
        return

    if args.test_telegram:
        send(cfg, "<b>Willhaben-Bot</b>\nVerbindung steht.")
        print("Testnachricht gesendet.")
        return

    if args.reset_block:
        state["meta"]["strikes"] = 0
        state["meta"]["blocked_until"] = 0
        save_state(state)
        print("Backoff zurueckgesetzt.")
        return

    if args.status:
        m = state["meta"]
        bu = float(m.get("blocked_until", 0) or 0)
        print(f"gemerkte Anzeigen : {len(state['seen'])}")
        print(f"Browser-Identitaet: Index {m.get('ua_index')}")
        print(f"Strikes           : {m.get('strikes', 0)}")
        print(f"Sperre bis        : "
              f"{datetime.fromtimestamp(bu).strftime('%d.%m. %H:%M') if bu > time.time() else 'keine'}")
        return

    fetcher = Fetcher(cfg, state)
    first_run = not state["seen"]
    if first_run:
        log.info("Erster Durchlauf: Bestand wird nur eingelesen, gemeldet wird ab dem naechsten.")

    base_interval = max(5, int(cfg["check_interval_minutes"])) * 60
    jitter = float(cfg["jitter_percent"]) / 100.0
    notified_block = False

    while True:
        now = time.time()
        if fetcher.blocked_until > now:
            wait = fetcher.blocked_until - now
            if cfg["notify_on_block"] and not notified_block:
                try:
                    send(cfg, "<b>Willhaben-Bot pausiert</b>\nWillhaben hat Abrufe "
                              f"abgewiesen. Naechster Versuch in {wait / 60:.0f} Minuten.")
                    notified_block = True
                except Exception:
                    pass
            log.warning("Noch gesperrt, warte %.0f Minuten", wait / 60)
            if args.once:
                return
            time.sleep(min(wait, 900))
            continue

        if fetcher.in_quiet_hours():
            log.info("Ruhezeit, kein Abruf")
            if args.once:
                return
            time.sleep(1800)
            continue

        notified_block = False
        try:
            n = run_cycle(cfg, state, fetcher, first_run)
            log.info("Durchlauf fertig: %d Nachrichten, %d IDs gemerkt", n, len(state["seen"]))
        except Blocked as e:
            log.error("Durchlauf abgebrochen: %s", e)
            save_state(state)
            if args.once:
                return
            continue
        except Exception as e:
            log.exception("Fehler im Durchlauf: %s", e)

        first_run = False
        if args.once:
            return
        sleep_for = base_interval * random.uniform(1 - jitter, 1 + jitter)
        log.info("Naechster Check in %.0f Minuten", sleep_for / 60)
        time.sleep(sleep_for)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nBeendet.")

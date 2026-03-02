#!/usr/bin/env python3
"""
Safe-mode person scraping example.

Features:
- Random delay between profiles
- Daily scrape cap
- Cache to skip already-scraped profiles
- Immediate stop on LinkedIn rate limit
"""
import asyncio
import json
import random
from datetime import datetime
from pathlib import Path

from linkedin_scraper.core.browser import BrowserManager
from linkedin_scraper.core.exceptions import RateLimitError, ScrapingError
from linkedin_scraper.core.utils import detect_rate_limit
from linkedin_scraper.scrapers.person import PersonScraper


# Update this list with target profile URLs.
PROFILE_URLS = [
    "https://www.linkedin.com/in/shrikant-ramachandran-2716448/",
]

# Safe-mode settings.
SESSION_FILE = "linkedin_session.json"
CACHE_FILE = Path("safe_people_cache.json")
STATE_FILE = Path("safe_people_state.json")
MIN_DELAY_SECONDS = 30
MAX_DELAY_SECONDS = 90
DAILY_MAX_PROFILES = 10


def load_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=True), encoding="utf-8")


def is_rate_limit_error(exc: Exception) -> bool:
    if isinstance(exc, RateLimitError):
        return True
    if isinstance(exc, ScrapingError) and "Rate limit" in str(exc):
        return True
    return False


async def main():
    today = datetime.now().date().isoformat()
    now_iso = lambda: datetime.now().isoformat(timespec="seconds")

    cache = load_json(CACHE_FILE, {})
    state = load_json(STATE_FILE, {"date": today, "count": 0})

    if state.get("date") != today:
        state = {"date": today, "count": 0}

    async with BrowserManager(headless=False) as browser:
        await browser.load_session(SESSION_FILE)
        print("Session loaded")

        # Pre-check throttling/challenge state before delays and scraping loop.
        print("Running throttle pre-check...")
        await browser.page.goto("https://www.linkedin.com/feed/")
        try:
            await detect_rate_limit(browser.page)
        except RateLimitError as exc:
            print("Rate limit detected during pre-check. Exiting early.")
            print(f"Reason: {exc}")
            return

        scraper = PersonScraper(browser.page)
        attempted = 0
        success = 0

        for url in PROFILE_URLS:
            if state["count"] >= DAILY_MAX_PROFILES:
                print(f"Daily cap reached ({DAILY_MAX_PROFILES}). Stopping.")
                break

            cached = cache.get(url, {})
            if cached.get("status") == "success":
                print(f"Skip cached profile: {url}")
                continue

            attempted += 1
            print(f"Scraping: {url}")
            try:
                person = await scraper.scrape(url)
                state["count"] += 1
                success += 1
                cache[url] = {
                    "status": "success",
                    "scraped_at": now_iso(),
                    "name": person.name,
                    "headline": person.headline,
                    "location": person.location,
                    "data": person.model_dump(),
                }
                save_json(CACHE_FILE, cache)
                save_json(STATE_FILE, state)
                print(f"Saved profile: {person.name}")
                delay = random.randint(MIN_DELAY_SECONDS, MAX_DELAY_SECONDS)
                print(f"Waiting {delay}s before next profile...")
                await asyncio.sleep(delay)
            except Exception as exc:
                if is_rate_limit_error(exc):
                    cache[url] = {
                        "status": "rate_limited",
                        "updated_at": now_iso(),
                        "error": str(exc),
                    }
                    save_json(CACHE_FILE, cache)
                    save_json(STATE_FILE, state)
                    print("Rate limit detected. Stopping immediately.")
                    break

                cache[url] = {
                    "status": "failed",
                    "updated_at": now_iso(),
                    "error": str(exc),
                }
                save_json(CACHE_FILE, cache)
                save_json(STATE_FILE, state)
                print(f"Failed profile (continuing): {url}")
                print(f"Error: {exc}")

        print("")
        print("Run summary")
        print(f"Attempted this run: {attempted}")
        print(f"Succeeded this run: {success}")
        print(f"Daily processed count: {state['count']}/{DAILY_MAX_PROFILES}")
        print(f"Cache file: {CACHE_FILE}")
        print(f"State file: {STATE_FILE}")


if __name__ == "__main__":
    asyncio.run(main())

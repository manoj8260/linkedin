#!/usr/bin/env python3
"""
Example: Scrape public LinkedIn profile fields only.

Outputs only:
- name
- headline
- location
- current_role
- current_company
- experiences
- educations
- public_profile_url
"""
import argparse
import asyncio
import json
import random
from typing import Any

from linkedin_scraper.core.browser import BrowserManager
from linkedin_scraper.core.exceptions import RateLimitError
from linkedin_scraper.core.auth import is_logged_in
from linkedin_scraper.core.utils import detect_rate_limit
from linkedin_scraper.scrapers.person import PersonScraper


def to_public_profile(person) -> dict[str, Any]:
    """Map full person model to public-only profile payload."""
    return {
        "name": person.name,
        "headline": person.headline,
        "location": person.location,
        "current_role": person.job_title,
        "current_company": person.company,
        "experiences": [exp.model_dump() for exp in person.experiences],
        "educations": [edu.model_dump() for edu in person.educations],
        "public_profile_url": person.linkedin_url,
    }


def save_partial_results(output_path: str, results: list[dict[str, Any]]) -> None:
    """Persist partial results so progress is not lost on failures."""
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)


async def randomized_delay(min_seconds: float, max_seconds: float, reason: str) -> None:
    """Sleep for a bounded random duration."""
    if max_seconds < min_seconds:
        min_seconds, max_seconds = max_seconds, min_seconds
    delay = random.uniform(min_seconds, max_seconds)
    print(f"{reason} Sleeping {delay:.1f}s...")
    await asyncio.sleep(delay)


def is_checkpoint_or_challenge(error: Exception) -> bool:
    """Detect hard-stop conditions that should end the run immediately."""
    message = str(error).lower()
    return any(
        phrase in message
        for phrase in ("checkpoint", "authwall", "captcha", "verify your identity")
    )


async def run_preflight_check(scraper: PersonScraper) -> bool:
    """
    Validate session health before scraping.

    Returns:
        True if session appears healthy, False otherwise.
    """
    page = scraper.page
    try:
        await page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded", timeout=60000)
        await detect_rate_limit(page)
    except RateLimitError as e:
        print(
            "Preflight failed: session is currently rate-limited or challenged "
            f"({e}). Suggested wait: {e.suggested_wait_time}s."
        )
        return False
    except Exception as e:
        print(f"Preflight warning: could not verify feed state ({e}).")
        return False

    try:
        if not await is_logged_in(page):
            print("Preflight failed: session is not authenticated. Recreate session file.")
            return False
    except Exception as e:
        print(f"Preflight warning: login state check failed ({e}).")
        return False

    print("Preflight passed: session looks healthy.")
    return True


async def scrape_public_profiles(
    profile_urls: list[str],
    session_file: str,
    headless: bool,
    output_path: str,
    min_delay: float,
    max_delay: float,
    retry_min_delay: float,
    retry_max_delay: float,
    max_attempts: int,
    preflight: bool,
) -> list[dict[str, Any]]:
    """Scrape profiles sequentially with low-volume pacing and partial saves."""
    results: list[dict[str, Any]] = []

    async with BrowserManager(headless=headless) as browser:
        await browser.load_session(session_file)
        scraper = PersonScraper(browser.page)

        if preflight:
            healthy = await run_preflight_check(scraper)
            if not healthy:
                save_partial_results(output_path, results)
                return results

        for index, profile_url in enumerate(profile_urls, start=1):
            if index > 1:
                await randomized_delay(
                    min_delay,
                    max_delay,
                    f"Cooldown before profile {index}/{len(profile_urls)}.",
                )

            print(f"Scraping {index}/{len(profile_urls)}: {profile_url}")

            for attempt in range(1, max_attempts + 1):
                try:
                    person = await scraper.scrape(profile_url)
                    results.append(to_public_profile(person))
                    save_partial_results(output_path, results)
                    print(f"Saved partial results to {output_path}")
                    break
                except RateLimitError as e:
                    if is_checkpoint_or_challenge(e):
                        print(
                            "Checkpoint/CAPTCHA challenge detected. "
                            "Stopping immediately to protect session."
                        )
                        save_partial_results(output_path, results)
                        return results

                    if attempt >= max_attempts:
                        print(
                            f"Rate limited for {profile_url}. "
                            f"Skipping after {max_attempts} attempts. "
                            f"Suggested wait: {e.suggested_wait_time}s."
                        )
                        save_partial_results(output_path, results)
                        break

                    print(
                        f"Rate limited for {profile_url}. "
                        f"Retrying {attempt + 1}/{max_attempts} with bounded delay."
                    )
                    await randomized_delay(
                        retry_min_delay,
                        retry_max_delay,
                        "Rate-limit backoff.",
                    )
                except Exception as e:
                    print(f"Failed for {profile_url}: {e}")
                    save_partial_results(output_path, results)
                    break

    return results


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scrape public LinkedIn profile fields only."
    )
    parser.add_argument(
        "urls",
        nargs="+",
        help="One or more LinkedIn public profile URLs (e.g. https://www.linkedin.com/in/username/)",
    )
    parser.add_argument(
        "--session-file",
        default="linkedin_session.json",
        help="Path to saved LinkedIn session file (default: linkedin_session.json)",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run browser in headless mode",
    )
    parser.add_argument(
        "--output",
        default="public_profiles.json",
        help="Output JSON path (default: public_profiles.json)",
    )
    parser.add_argument(
        "--min-delay",
        type=float,
        default=20,
        help="Minimum random delay between profiles in seconds (default: 20)",
    )
    parser.add_argument(
        "--max-delay",
        type=float,
        default=45,
        help="Maximum random delay between profiles in seconds (default: 45)",
    )
    parser.add_argument(
        "--retry-min-delay",
        type=float,
        default=75,
        help="Minimum delay before retry after rate limit in seconds (default: 75)",
    )
    parser.add_argument(
        "--retry-max-delay",
        type=float,
        default=120,
        help="Maximum delay before retry after rate limit in seconds (default: 120)",
    )
    parser.add_argument(
        "--max-attempts",
        type=int,
        default=2,
        help="Maximum attempts per profile (default: 2)",
    )
    parser.add_argument(
        "--skip-preflight",
        action="store_true",
        help="Skip session health preflight check",
    )
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    results = await scrape_public_profiles(
        profile_urls=args.urls,
        session_file=args.session_file,
        headless=args.headless,
        output_path=args.output,
        min_delay=args.min_delay,
        max_delay=args.max_delay,
        retry_min_delay=args.retry_min_delay,
        retry_max_delay=args.retry_max_delay,
        max_attempts=max(1, args.max_attempts),
        preflight=not args.skip_preflight,
    )

    save_partial_results(args.output, results)
    print(f"Saved {len(results)} public profile record(s) to {args.output}")


if __name__ == "__main__":
    asyncio.run(main())

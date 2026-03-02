#!/usr/bin/env python3
"""
Extract LinkedIn profile data via ContactOut API.

Usage examples:
    python -m samples.contactout_linkedin_extract --profile https://www.linkedin.com/in/example-person/
    python -m samples.contactout_linkedin_extract --input-file profiles.txt --output contactout_results.json

Environment variables:
    CONTACTOUT_API_TOKEN   Required API token
    CONTACTOUT_BASE_URL    Optional, defaults to https://api.contactout.com
"""
import argparse
import json
import time
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv
import os


DEFAULT_BASE_URL = "https://api.contactout.com"
DEFAULT_ENDPOINT = "/v1/linkedin/enrich"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract LinkedIn profile data using ContactOut API."
    )
    parser.add_argument(
        "--profile",
        action="append",
        default=[],
        help="LinkedIn profile URL. Can be passed multiple times.",
    )
    parser.add_argument(
        "--input-file",
        type=Path,
        help="Path to text file containing one LinkedIn profile URL per line.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("contactout_results.json"),
        help="Path to save JSON output.",
    )
    parser.add_argument(
        "--sleep-seconds",
        type=float,
        default=1.1,
        help="Delay between requests. 1.1 sec ~= 54 req/min.",
    )
    parser.add_argument(
        "--timeout-seconds",
        type=int,
        default=30,
        help="HTTP timeout in seconds.",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=3,
        help="Max retries for transient failures (429/5xx).",
    )
    return parser.parse_args()


def load_profile_urls(args: argparse.Namespace) -> list[str]:
    urls: list[str] = []
    urls.extend(args.profile)

    if args.input_file:
        if not args.input_file.exists():
            raise FileNotFoundError(f"Input file not found: {args.input_file}")
        for line in args.input_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                urls.append(line)

    deduped = list(dict.fromkeys(urls))
    if not deduped:
        raise ValueError("No profiles provided. Use --profile or --input-file.")

    return deduped


def is_regular_linkedin_profile(url: str) -> bool:
    lowered = url.lower()
    if "linkedin.com/in/" not in lowered and "linkedin.com/pub/" not in lowered:
        return False
    if "linkedin.com/sales/" in lowered or "linkedin.com/talent/" in lowered:
        return False
    return True


def request_profile(
    session: requests.Session,
    base_url: str,
    endpoint: str,
    token: str,
    profile_url: str,
    timeout_seconds: int,
    max_retries: int,
) -> dict[str, Any]:
    url = f"{base_url.rstrip('/')}{endpoint}"
    params = {"profile": profile_url}
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "token": token,
    }

    for attempt in range(1, max_retries + 1):
        try:
            response = session.get(url, params=params, headers=headers, timeout=timeout_seconds)
            if response.status_code in (429, 500, 502, 503, 504):
                if attempt == max_retries:
                    return {
                        "ok": False,
                        "status_code": response.status_code,
                        "error": f"Transient API error after retries: {response.text[:500]}",
                    }
                wait_seconds = attempt * 2
                print(
                    f"Transient API status {response.status_code} for {profile_url}. "
                    f"Retrying in {wait_seconds}s ({attempt}/{max_retries})..."
                )
                time.sleep(wait_seconds)
                continue

            payload = response.json()
            if response.ok:
                return {"ok": True, "status_code": response.status_code, "data": payload}
            return {
                "ok": False,
                "status_code": response.status_code,
                "error": payload,
            }
        except requests.RequestException as exc:
            if attempt == max_retries:
                return {"ok": False, "status_code": None, "error": str(exc)}
            wait_seconds = attempt * 2
            print(
                f"Network error for {profile_url}: {exc}. "
                f"Retrying in {wait_seconds}s ({attempt}/{max_retries})..."
            )
            time.sleep(wait_seconds)

    return {"ok": False, "status_code": None, "error": "Unknown error"}


def main() -> None:
    load_dotenv()
    args = parse_args()

    token = os.getenv("CONTACTOUT_API_TOKEN", "").strip()
    base_url = os.getenv("CONTACTOUT_BASE_URL", DEFAULT_BASE_URL).strip()
    endpoint = DEFAULT_ENDPOINT

    if not token:
        raise SystemExit("Missing CONTACTOUT_API_TOKEN in environment or .env file.")

    profile_urls = load_profile_urls(args)
    results: dict[str, Any] = {"success": {}, "failed": {}}

    with requests.Session() as session:
        for index, profile_url in enumerate(profile_urls, start=1):
            print(f"[{index}/{len(profile_urls)}] {profile_url}")

            if not is_regular_linkedin_profile(profile_url):
                results["failed"][profile_url] = {
                    "ok": False,
                    "status_code": None,
                    "error": "Only regular LinkedIn profile URLs are supported (/in/ or /pub/).",
                }
                print("  Skipped: unsupported LinkedIn URL format")
                continue

            response = request_profile(
                session=session,
                base_url=base_url,
                endpoint=endpoint,
                token=token,
                profile_url=profile_url,
                timeout_seconds=args.timeout_seconds,
                max_retries=args.max_retries,
            )

            if response["ok"]:
                results["success"][profile_url] = response["data"]
                status_code = response.get("status_code")
                print(f"  OK (HTTP {status_code})")
            else:
                results["failed"][profile_url] = response
                status_code = response.get("status_code")
                print(f"  Failed (HTTP {status_code})")

            if index < len(profile_urls):
                time.sleep(args.sleep_seconds)

    args.output.write_text(json.dumps(results, indent=2, ensure_ascii=True), encoding="utf-8")
    print("")
    print(f"Done. Saved results to {args.output}")
    print(f"Success: {len(results['success'])}, Failed: {len(results['failed'])}")


if __name__ == "__main__":
    main()

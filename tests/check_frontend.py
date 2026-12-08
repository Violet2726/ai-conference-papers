"""Browser regression checks for the built static site. Start the local server first."""
import argparse
from playwright.sync_api import sync_playwright

from .frontend_support import SHARD_COUNT, URL, validate_corpus
from .frontend_workbench import capture_review_screenshots, deep_link, edition_provenance, mobile, workbench
from .frontend_recovery import failure_cases, full_load, storage_and_math_fallback
from .frontend_data import boundary_records, corrected_data_records, real_scientific_tildes
from .frontend_exports import export_and_tabs
from .frontend_performance import performance_measurements


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=URL)
    parser.add_argument("--browser", default="chrome", choices=("chrome", "firefox", "webkit"))
    parser.add_argument("--channel", help="browser channel (e.g. chrome); omit to use the Playwright-managed build")
    parser.add_argument("--full", action="store_true")
    parser.add_argument(
        "--performance",
        action="store_true",
        help="run only the performance budget gate (real data, no other checks)",
    )
    args = parser.parse_args()
    if args.full:
        validate_corpus()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=args.channel) if args.browser == "chrome" else getattr(playwright, args.browser).launch(channel=args.channel)
        url = args.url.rstrip("/") + "/"
        try:
            if args.performance:
                performance_measurements(browser, url)
                print(args.browser, browser.version)
                return
            workbench(browser, url, args.browser == "chrome")
            print("PASS workbench, keyboard, search, filters, URL, list, comparison and exports", flush=True)
            mobile(browser, url, args.browser == "firefox")
            print("PASS mobile staging, reader and appearance", flush=True)
            deep_link(browser, url)
            print("PASS deep link and local math rendering", flush=True)
            edition_provenance(browser, url)
            if args.full:
                failure_cases(browser, url)
                print("PASS recovery from manifest, network, gzip, parse, storage and clipboard failure", flush=True)
                full_load(browser, url)
                print("PASS pause, resume, complete corpus, deduplication and range reset", flush=True)
                export_and_tabs(browser, url)
                print(f"PASS complete {SHARD_COUNT:,}-paper exports and concurrent reading-list updates", flush=True)
                corrected_data_records(browser, url)
                print("PASS corrected SIGIR source record, exports and mathematical abstract", flush=True)
                real_scientific_tildes(browser, url)
                boundary_records(browser, url)
                print("PASS long fields, missing data and unsafe-link handling", flush=True)
                storage_and_math_fallback(browser, url)
                print("PASS local data, recovery from damaged entries and text fallback", flush=True)
                performance_measurements(browser, url)
                capture_review_screenshots(browser, url)
            print(args.browser, browser.version)
        finally:
            browser.close()


if __name__ == "__main__":
    main()

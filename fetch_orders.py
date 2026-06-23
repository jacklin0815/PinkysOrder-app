"""
Daily order fetcher for PinkysOrder-app.

Target: https://pinkysorders.com/purchaseorders/cad-requests.php
Schedule: every day at 8:00 AM (cron: 0 8 * * *)
Usage:   cd "/Users/jacklin0815/Projects/Business Apps/PinkysOrder-app" && python3 fetch_orders.py

Logs into the external customer portal, finds rows with "Incomplete" or
"Needs Revisions" status updated within the last 24 hours, extracts text
and files, creates orders in the local database, assigns to Sales1,
and auto-translates.
"""

import os
import sys
import re
import time
import logging
from datetime import datetime, timedelta, timezone
from io import BytesIO
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

# Add the app directory to path so we can import db and translate
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from db import (
    get_db,
    get_user_by_username,
    create_user,
    create_order,
    add_file,
    get_files,
    update_translation,
)
from translate import translate_to_chinese

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

BASE_URL = "https://pinkysorders.com"
LOGIN_URL = urljoin(BASE_URL, "/purchaseorders/cad-requests.php")
CAD_REQUESTS_URL = urljoin(BASE_URL, "/purchaseorders/cad-requests.php")

USERNAME = os.environ.get("PINKYS_USERNAME")
PASSWORD = os.environ.get("PINKYS_PASSWORD")
if not USERNAME or not PASSWORD:
    raise RuntimeError("PINKYS_USERNAME and PINKYS_PASSWORD environment variables are required")

DEFAULT_SALES_USERNAME = "Sales1"
UPLOADS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "uploads")
CUSTOMER_DIR = os.path.join(UPLOADS_DIR, "customer")

LOOKBACK_HOURS = 24
TRANSLATION_UNAVAILABLE_TEXT = "[Translation unavailable. Please translate manually.]"

# Status values in the external system that we consider actionable
ACTIONABLE_STATUSES = {"Incomplete", "Needs Revisions"}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("fetch_orders")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def ensure_sales1():
    """Find or create the Sales1 user. Returns the user dict."""
    user = get_user_by_username(DEFAULT_SALES_USERNAME)
    if user:
        log.info("Sales1 user found (id=%s)", user["id"])
        return user

    user_id = create_user(DEFAULT_SALES_USERNAME, "sales1", "sales")
    if user_id is None:
        log.error("Failed to create Sales1 user")
        sys.exit(1)
    log.info("Created Sales1 user (id=%s)", user_id)
    return get_user_by_username(DEFAULT_SALES_USERNAME)


def save_downloaded_file(content, filename):
    """Save a downloaded file to uploads/customer/ and return (orig_name, stored_name)."""
    import uuid
    from werkzeug.utils import secure_filename

    safe_name = secure_filename(filename)
    unique_name = f"{uuid.uuid4().hex}_{safe_name}"
    filepath = os.path.join(CUSTOMER_DIR, unique_name)
    with open(filepath, "wb") as f:
        f.write(content)
    log.info("Saved file: %s -> %s", filename, unique_name)
    return safe_name, unique_name


def parse_date(text):
    """Try to parse a date string from the external site into a datetime."""
    if not text:
        return None
    text = text.strip()
    formats = [
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
        "%m/%d/%Y %H:%M:%S",
        "%m/%d/%Y",
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y",
        "%b %d, %Y",
        "%B %d, %Y",
        "%Y-%m-%dT%H:%M:%S",
    ]
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    # Last resort: try fuzzy parsing
    try:
        from dateutil.parser import parse as fuzzy_parse
        return fuzzy_parse(text)
    except (ImportError, ValueError):
        return None


def is_recent(date_obj):
    """Check if the parsed date is within the lookback window."""
    if date_obj is None:
        return True  # If we can't parse the date, include it to be safe
    cutoff = datetime.now() - timedelta(hours=LOOKBACK_HOURS)
    return date_obj >= cutoff


def order_already_imported(text):
    """Check if an order with the same original_text already exists."""
    conn = get_db()
    row = conn.execute(
        "SELECT id FROM orders WHERE original_text = ? LIMIT 1", (text,)
    ).fetchone()
    conn.close()
    if row:
        log.info("Order already exists for text starting with: %.80s...", text)
        return True
    return False


# ---------------------------------------------------------------------------
# Main scraping logic
# ---------------------------------------------------------------------------

def login(session):
    """Log into the external site and return True on success."""
    log.info("Logging into %s as %s ...", LOGIN_URL, USERNAME)

    # First GET to obtain any CSRF token or cookies
    resp = session.get(LOGIN_URL, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    # Look for common CSRF token patterns
    csrf_token = None
    for name in ("csrf_token", "csrf", "_token", "token"):
        tag = soup.find("input", {"name": name})
        if tag and tag.get("value"):
            csrf_token = (name, tag["value"])
            break

    # Build login payload
    payload = {
        "username": USERNAME,
        "password": PASSWORD,
    }
    if csrf_token:
        payload[csrf_token[0]] = csrf_token[1]

    # Also grab any other hidden inputs
    for hidden in soup.find_all("input", {"type": "hidden"}):
        name = hidden.get("name")
        value = hidden.get("value", "")
        if name and name not in payload:
            payload[name] = value

    resp = session.post(LOGIN_URL, data=payload, timeout=30)
    resp.raise_for_status()

    # Simple login check: look for common failure indicators in the response
    text_lower = resp.text.lower()
    if any(phrase in text_lower for phrase in (
        "invalid username", "invalid password", "login failed",
        "wrong password", "incorrect password", "please log in",
    )):
        log.error("Login failed — check credentials")
        return False

    log.info("Login successful")
    return True


def fetch_cad_requests(session):
    """Fetch the CAD requests page and parse actionable rows."""
    log.info("Fetching CAD requests page ...")
    resp = session.get(CAD_REQUESTS_URL, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    # Find the table — look for common table patterns
    tables = soup.find_all("table")
    if not tables:
        log.warning("No tables found on the page")
        return []

    # Try to find the most likely data table (heuristic: the one with the most rows)
    best_table = max(tables, key=lambda t: len(t.find_all("tr")))
    rows = best_table.find_all("tr")

    # Find header row to locate column indices
    headers = []
    header_row = rows[0] if rows else None
    if header_row:
        headers = [th.get_text(strip=True).lower() for th in header_row.find_all(["th", "td"])]

    # Try to identify key columns by header name
    col_status = None
    col_cad_req = None
    col_date = None
    col_text = None
    for i, h in enumerate(headers):
        hl = h.lower()
        if "status" in hl:
            col_status = i
        elif "cad" in hl or "req" in hl or "request" in hl:
            col_cad_req = i
        elif "date" in hl or "updated" in hl or "modified" in hl:
            col_date = i
        elif "text" in hl or "description" in hl or "notes" in hl or "details" in hl:
            col_text = i

    log.info("Detected columns — status:%s cad_req:%s date:%s text:%s",
             col_status, col_cad_req, col_date, col_text)

    actionable = []
    for row in rows[1:]:  # Skip header
        cells = row.find_all(["td", "th"])
        if len(cells) < 2:
            continue

        # Check status
        status_text = ""
        if col_status is not None and col_status < len(cells):
            status_text = cells[col_status].get_text(strip=True)
            # Remove emoji/symbol prefixes like *️⃣ or ❌️
            status_text = re.sub(r'^[^\w\s]+', '', status_text).strip()

        if status_text not in ACTIONABLE_STATUSES:
            continue

        # Check date if available
        date_text = ""
        if col_date is not None and col_date < len(cells):
            date_text = cells[col_date].get_text(strip=True)
        parsed_date = parse_date(date_text)
        if not is_recent(parsed_date):
            log.info("Skipping row — date %s is outside lookback window", date_text)
            continue

        # Get the CAD Req link
        link_url = None
        if col_cad_req is not None and col_cad_req < len(cells):
            link = cells[col_cad_req].find("a")
            if link and link.get("href"):
                link_url = urljoin(BASE_URL, link["href"])

        # Get text content directly if available in the row
        row_text = ""
        if col_text is not None and col_text < len(cells):
            row_text = cells[col_text].get_text(strip=True)

        actionable.append({
            "status": status_text,
            "link": link_url,
            "date": date_text,
            "row_text": row_text,
            "cells": [c.get_text(strip=True) for c in cells],
        })

    log.info("Found %d actionable rows", len(actionable))
    return actionable


def fetch_order_detail(session, item):
    """Follow the CAD Req link and extract full text and file download links."""
    result = {"text": item.get("row_text", ""), "files": []}

    link = item.get("link")
    if not link:
        return result

    log.info("Fetching detail page: %s", link)
    try:
        resp = session.get(link, timeout=30)
        resp.raise_for_status()
    except requests.RequestException as e:
        log.warning("Failed to fetch detail page: %s", e)
        return result

    soup = BeautifulSoup(resp.text, "html.parser")

    # Extract all visible text from the detail page (body or main content area)
    main_content = soup.find("main") or soup.find("article") or soup.find("body")
    if main_content:
        # Get text from paragraphs, divs, etc but skip script/style
        for tag in main_content.find_all(["script", "style", "nav", "header", "footer"]):
            tag.decompose()

        paragraphs = main_content.find_all(["p", "div", "td", "li", "pre", "span"])
        lines = []
        for p in paragraphs:
            t = p.get_text(strip=True)
            if t and len(t) > 3:
                lines.append(t)
        if lines:
            result["text"] = "\n".join(lines)

    # Find download links for files (images, PDFs, etc)
    file_extensions = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf", ".dwg", ".dxf", ".zip", ".doc", ".docx", ".xls", ".xlsx"}
    for link_tag in soup.find_all("a", href=True):
        href = link_tag["href"]
        ext = href.rsplit(".", 1)[-1].lower() if "." in href else ""
        if f".{ext}" in file_extensions:
            file_url = urljoin(BASE_URL, href)
            filename = href.rsplit("/", 1)[-1] if "/" in href else href
            result["files"].append({"url": file_url, "filename": filename})

    # Also look for image tags
    for img_tag in soup.find_all("img", src=True):
        src = img_tag["src"]
        if not src.startswith("data:"):
            file_url = urljoin(BASE_URL, src)
            filename = src.rsplit("/", 1)[-1] if "/" in src else src
            if "?" in filename:
                filename = filename.split("?")[0]
            result["files"].append({"url": file_url, "filename": filename})

    log.info("Detail page: %d chars of text, %d files", len(result["text"]), len(result["files"]))
    return result


def download_files(session, files):
    """Download files from URLs and return list of (orig_name, stored_name) tuples."""
    downloaded = []
    for f in files:
        try:
            resp = session.get(f["url"], timeout=60)
            resp.raise_for_status()
            orig, stored = save_downloaded_file(resp.content, f["filename"])
            downloaded.append((orig, stored))
        except requests.RequestException as e:
            log.warning("Failed to download %s: %s", f["url"], e)
    return downloaded


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def main():
    log.info("=" * 50)
    log.info("Starting order fetch run")

    os.makedirs(CUSTOMER_DIR, exist_ok=True)

    # Ensure Sales1 exists
    sales1 = ensure_sales1()

    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
    })

    # Login
    if not login(session):
        log.error("Aborting — login failed")
        sys.exit(1)

    # Fetch actionable rows
    items = fetch_cad_requests(session)
    if not items:
        log.info("No actionable items found — nothing to import")
        return

    imported = 0
    for item in items:
        # Get full detail from the linked page
        detail = fetch_order_detail(session, item)

        text = detail["text"].strip()
        if not text:
            log.warning("Skipping item — no text content extracted")
            continue

        # Skip duplicates
        if order_already_imported(text):
            continue

        # Create the order
        order_id = create_order(text, customer_id=None, assigned_sales_id=sales1["id"])
        log.info("Created order #%d", order_id)

        # Download and attach files
        downloaded = download_files(session, detail["files"])
        for orig_name, stored_name in downloaded:
            add_file(order_id, "customer", orig_name, stored_name)

        # Auto-translate
        try:
            translated = translate_to_chinese(text)
            update_translation(order_id, translated)
            log.info("Order #%d translated successfully", order_id)
        except Exception as e:
            log.error("Translation failed for order #%d: %s", order_id, e)
            update_translation(order_id, TRANSLATION_UNAVAILABLE_TEXT)

        imported += 1
        # Small delay between items to be polite
        time.sleep(2)

    log.info("Run complete — imported %d new orders", imported)


if __name__ == "__main__":
    main()

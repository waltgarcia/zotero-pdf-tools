#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Batch-download missing article PDFs from Sci-Hub and attach them to a Zotero
library (Zotero 7+/9 compatible).

Given a collection name (or the whole library), reads every item's DOI from
the Zotero SQLite database, queries Sci-Hub mirrors with a browser
User-Agent, downloads the PDF, validates it, and registers it as a child
attachment of the correct parent item.

IMPORTANT: Zotero must be CLOSED while this script runs (it writes directly
to ~/Zotero/zotero.sqlite). Restart Zotero afterwards to see the changes.

Usage:
  python3 scihub_download.py "Collection Name" [--limite N]
  python3 scihub_download.py --todo
"""
import argparse
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time

DB = os.path.expanduser("~/Zotero/zotero.sqlite")
STORAGE = os.path.expanduser("~/Zotero/storage")

# Sci-Hub blocks any non-browser UA with 403. It ALSO blocks requests that
# include an Accept-Language header, so keep only UA + Accept.
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
HEADERS = ["-A", UA,
           "-H", "Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"]
MIRRORS = ["https://sci-hub.ru/", "https://sci-hub.st/", "https://sci-hub.se/"]

FIELD_TITLE = 1   # fields.fieldID for 'title'
FIELD_DOI = 8     # fields.fieldID for 'DOI'


def get_collection_id(conn, name):
    row = conn.execute(
        "SELECT collectionID FROM collections WHERE collectionName=?",
        (name,)
    ).fetchone()
    return row[0] if row else None


def get_items_with_doi(conn, coll_id=None):
    """Return (itemID, title, doi) rows: items with a DOI, no attachment,
    and not hidden in deletedItems. When coll_id is None, scans the whole
    library."""
    base_where = (
        "i.itemTypeID NOT IN (1,2,3,4,14) "
        "AND (SELECT COUNT(*) FROM itemData idv "
        "     WHERE idv.itemID=i.itemID AND idv.fieldID=8) > 0 "
        "AND NOT EXISTS (SELECT 1 FROM itemAttachments a "
        "               WHERE a.parentItemID=i.itemID) "
        "AND NOT EXISTS (SELECT 1 FROM deletedItems d "
        "               WHERE d.itemID=i.itemID)"
    )
    title_sql = ("(SELECT v.value FROM itemData idv "
                 " JOIN itemDataValues v ON v.valueID=idv.valueID "
                 " WHERE idv.itemID=i.itemID AND idv.fieldID=1) AS title")
    doi_sql = ("(SELECT v.value FROM itemData idv "
               " JOIN itemDataValues v ON v.valueID=idv.valueID "
               " WHERE idv.itemID=i.itemID AND idv.fieldID=8) AS doi")

    if coll_id is None:
        return conn.execute(
            f"SELECT DISTINCT i.itemID, {title_sql}, {doi_sql} "
            f"FROM items i WHERE {base_where} ORDER BY i.itemID"
        ).fetchall()
    return conn.execute(
        f"SELECT DISTINCT i.itemID, {title_sql}, {doi_sql} "
        f"FROM collectionItems ci JOIN items i ON i.itemID=ci.itemID "
        f"WHERE ci.collectionID=? AND {base_where}",
        (coll_id,)
    ).fetchall()


def has_attachment(conn, parent_id):
    return conn.execute(
        "SELECT 1 FROM itemAttachments WHERE parentItemID=?",
        (parent_id,)
    ).fetchone() is not None


def get_pdf_url(doi):
    """Query mirrors and return the direct PDF URL, or None."""
    for mirror in MIRRORS:
        url = f"{mirror}{doi}"
        r = subprocess.run(
            ["curl", "-sL", "--max-time", "25"] + HEADERS +
            ["-o", "/tmp/sh_page.html", "-w", "%{http_code}", url],
            capture_output=True, text=True,
        )
        if r.stdout.strip() != "200":
            continue
        try:
            html = open("/tmp/sh_page.html", encoding="utf-8",
                        errors="replace").read()
        except OSError:
            continue
        # Sci-Hub's current layout exposes the PDF in a meta tag
        m = re.search(r'citation_pdf_url"\s+content="([^"]+)"', html)
        if m:
            path = m.group(1)
            if path.startswith("http"):
                return path
            if path.startswith("//"):
                return "https:" + path
            return mirror.rstrip("/") + (path if path.startswith("/") else "/" + path)
        # Fallback: old layouts
        m2 = re.search(r'(?:embed|iframe)[^>]*src="([^"]+)"', html)
        if m2:
            return m2.group(1)
    return None


def download_pdf(pdf_url, dest):
    """Download and validate a PDF file. Returns True on success."""
    r = subprocess.run(
        ["curl", "-sL", "--max-time", "60"] + HEADERS +
        ["-o", dest, "-w", "%{http_code}", pdf_url],
        capture_output=True, text=True,
    )
    if r.stdout.strip() != "200":
        return False
    if not os.path.exists(dest) or os.path.getsize(dest) < 1000:
        return False
    with open(dest, "rb") as f:
        return f.read(5).startswith(b"%PDF")


def new_key(conn):
    row = conn.execute("SELECT MAX(CAST(key AS INTEGER)) FROM items").fetchone()
    return str((row[0] or 0) + 1)


def attach_pdf(conn, parent_id, pdf_path, title):
    """Insert a child attachment item and copy the file into storage.
    Zotero 9 schema: itemAttachments uses 'path', no 'version' column."""
    key = new_key(conn)
    item_id = conn.execute(
        "INSERT INTO items (key, itemTypeID, libraryID, dateAdded, "
        "dateModified, clientDateModified, synced, version) "
        "VALUES (?, 14, 1, datetime('now'), datetime('now'), "
        "datetime('now'), 0, 1)",
        (key,),
    ).lastrowid

    safe_title = re.sub(r'[/\\:*?"<>|]', '_', title)
    conn.execute(
        "INSERT INTO itemAttachments (itemID, parentItemID, linkMode, "
        "contentType, path, syncState) VALUES (?, ?, 1, 'application/pdf', ?, 0)",
        (item_id, parent_id, f"storage:{safe_title}"),
    )

    vid = conn.execute(
        "SELECT valueID FROM itemDataValues WHERE value=?",
        (title,),
    ).fetchone()
    if not vid:
        conn.execute("INSERT INTO itemDataValues (value) VALUES (?)", (title,))
        vid = conn.execute(
            "SELECT valueID FROM itemDataValues WHERE value=?", (title,)
        ).fetchone()
    conn.execute(
        "INSERT INTO itemData (itemID, fieldID, valueID) VALUES (?, ?, ?)",
        (item_id, FIELD_TITLE, vid[0]),
    )

    dest_dir = os.path.join(STORAGE, key)
    os.makedirs(dest_dir, exist_ok=True)
    shutil.copy2(pdf_path, os.path.join(dest_dir, safe_title))
    return item_id


def main():
    ap = argparse.ArgumentParser(
        description="Download missing PDFs from Sci-Hub into Zotero.")
    ap.add_argument("coleccion", nargs="?", default=None,
                    help="Collection name, or use --todo for the whole library")
    ap.add_argument("--todo", action="store_true",
                    help="Process the whole library")
    ap.add_argument("--limite", type=int, default=0,
                    help="Only process the first N items")
    args = ap.parse_args()

    if not os.path.exists(DB):
        print("ERROR: zotero.sqlite not found — is Zotero closed?")
        sys.exit(1)

    conn = sqlite3.connect(DB, timeout=30)
    conn.execute("PRAGMA busy_timeout=30000")

    if args.coleccion:
        coll = get_collection_id(conn, args.coleccion)
        if not coll:
            print(f"Collection '{args.coleccion}' not found")
            sys.exit(1)
        items = get_items_with_doi(conn, coll)
        print(f"Collection '{args.coleccion}': {len(items)} pending items with DOI")
    else:
        items = get_items_with_doi(conn, None)
        print(f"Whole library: {len(items)} pending items with DOI")

    if args.limite:
        items = items[:args.limite]

    ok = fail = skip = 0
    for iid, title, doi in items:
        title = title or "untitled"
        if not doi:
            print(f"  - {title[:50]}: NO DOI")
            skip += 1
            continue
        if has_attachment(conn, iid):
            print(f"  - {title[:50]}: already has PDF")
            skip += 1
            continue
        pdf_url = get_pdf_url(doi.strip())
        if not pdf_url:
            print(f"  X {title[:50]}: not found in Sci-Hub")
            fail += 1
            continue
        dest = f"/tmp/scihub_dl_{iid}.pdf"
        if download_pdf(pdf_url, dest):
            attach_pdf(conn, iid, dest, f"{title[:80]}.pdf")
            conn.commit()
            print(f"  OK {title[:50]}: PDF attached")
            ok += 1
        else:
            print(f"  X {title[:50]}: download failed")
            fail += 1
        time.sleep(1)

    print(f"\n=== SUMMARY: {ok} OK, {fail} failed, {skip} skipped ===")
    conn.close()


if __name__ == "__main__":
    main()

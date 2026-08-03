# scihub-download

Batch download of missing article PDFs from Sci-Hub and automatic attachment
into a Zotero library (Zotero 7+ / 9 compatible).

Given a Zotero collection name (or the whole library), the script reads every
item's DOI directly from the Zotero SQLite database, queries Sci-Hub mirrors
with a browser User-Agent, downloads the PDF, validates it, and registers it
as a child attachment of the correct parent item — no manual clicking.

## Why this exists

Sci-Hub blocks any non-browser User-Agent with HTTP 403 (including Zotero's
own fetch engine, which is Firefox-based). The known workarounds:

| Approach | Result |
|---|---|
| Zotero HTTP request with default UA | 403 blocked |
| Zotero HTTP request with custom `User-Agent` header | silently ignored (Gecko forbidden header) |
| curl with browser UA (Chrome) | 200, PDF served |
| curl with browser UA **plus** `Accept-Language` header | **403 blocked** |

So this script shells out to `curl` with a Chrome User-Agent and *no*
`Accept-Language` header. That combination is what makes the download work.

## Requirements

- Python 3.8+
- `curl` (preinstalled on macOS and most Linux distros)
- A Zotero library. Zotero **must be closed** while the script runs, because it
  writes directly to `~/Zotero/zotero.sqlite`. Restart Zotero afterwards to see
  the new attachments in the UI.

## Usage

Download missing PDFs for a single collection:

```bash
python3 scihub_download.py "NPWT / Presión Negativa"
```

Download missing PDFs for the whole library:

```bash
python3 scihub_download.py --todo
```

Limit the number of items processed (dry-run style, useful for testing):

```bash
python3 scihub_download.py "Diabetic foot" --limite 5
```

## How it works

1. Opens `~/Zotero/zotero.sqlite` (SQLite) with a 30s busy timeout.
2. Selects items that have a DOI, no existing attachment, and are not in the
   `deletedItems` table (Zotero hides those from the UI).
3. For each DOI, queries the Sci-Hub mirrors in order
   (`sci-hub.ru`, `sci-hub.st`, `sci-hub.se`) with a Chrome User-Agent.
4. Extracts the PDF URL from the page — it reads the
   `<meta name="citation_pdf_url">` tag first (Sci-Hub's current layout), with
   fallbacks to `<embed>`/`<iframe>` tags.
5. Downloads the PDF with `curl`, validates the `%PDF` magic bytes and a
   minimum size (1 KB).
6. Registers the attachment in Zotero's schema (Zotero 7+/9: the
   `itemAttachments` table uses `path` instead of the old `filename` column,
   and has no `version` column).
7. Copies the file into `~/Zotero/storage/<attachment-key>/` so Zotero finds
   it, and commits the transaction.

## Zotero 9 schema notes

The Zotero 9 schema differs from older versions in ways that break naive
inserts:

- `itemAttachments.path` stores `storage:<filename>` (the old `filename`
  column is gone).
- `itemAttachments` has no `version` column.
- Filenames are sanitized (`/ \ : * ? " < > |` become `_`) so article titles
  containing slashes do not break storage paths.
- Attachment items are inserted with `itemTypeID = 14` and linked to their
  parent via `parentItemID`.

## Output

Each item prints one line with an emoji status:

- `PDF adjuntado` — downloaded and attached
- `no encontrado en Sci-Hub` — DOI not available on any mirror (book chapters,
  very old or non-indexed articles)
- `descarga fallida` — mirror responded but the file was not a valid PDF
- `ya tiene PDF` / `SIN DOI` — skipped

A summary line is printed at the end.

## Privacy

This script only reads article metadata (titles, DOIs) and downloads PDFs. It
does not upload anything anywhere, does not read your personal data, and
contains no tokens or credentials. Use it at your own discretion regarding
copyright in your jurisdiction.

## License

MIT

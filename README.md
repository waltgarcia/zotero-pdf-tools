# zotero-pdf-tools

Two command-line tools that turn a Zotero library into a fully-populated
research database: download missing article PDFs from Sci-Hub, and extract
bibliographic references from any article PDF into `.bib`/`.ris` (or directly
into a Zotero collection).

Both tools are Python 3 (stdlib only) and write directly to Zotero's SQLite
database, so **Zotero must be closed while they run**. Restart Zotero after
each run to see the changes in the UI.

```
zotero-pdf-tools/
├── scihub_download.py   # batch-download PDFs for a collection / whole library
└── refs_from_pdf.py     # extract references from a PDF -> .bib/.ris or Zotero
```

---

## Tool 1: `scihub_download.py` — batch PDF downloader

Given a Zotero collection name (or the whole library), reads every item's DOI
from the Zotero SQLite database, queries Sci-Hub mirrors with a browser
User-Agent, downloads the PDF, validates it, and registers it as a child
attachment of the correct parent item — no manual clicking.

### Requirements

- Python 3.8+
- `curl` (preinstalled on macOS and most Linux distros)
- Zotero library with DOIs. Zotero **must be closed** while running.

### Usage

```bash
# Missing PDFs for a single collection
python3 scihub_download.py "NPWT / Presión Negativa"

# Missing PDFs for the whole library
python3 scihub_download.py --todo

# Limit the number of items (testing)
python3 scihub_download.py "Diabetic foot" --limite 5
```

### How it works

1. Opens `~/Zotero/zotero.sqlite` with a 30s busy timeout.
2. Selects items that have a DOI, no existing attachment, and are not in the
   `deletedItems` table (Zotero hides those from the UI).
3. Queries Sci-Hub mirrors in order (`sci-hub.ru`, `.st`, `.se`) with a Chrome
   User-Agent.
4. Extracts the PDF URL from `<meta name="citation_pdf_url">` (Sci-Hub's
   current layout), falling back to `<embed>`/`<iframe>` tags.
5. Downloads the PDF, validates the `%PDF` magic bytes and a minimum size.
6. Registers the attachment in Zotero's schema and copies the file into
   `~/Zotero/storage/<attachment-key>/`.

### Why this works when other approaches fail

Sci-Hub blocks any non-browser User-Agent with HTTP 403 — including Zotero's
own fetch engine, which is Firefox-based:

| Approach | Result |
|---|---|
| Zotero HTTP request with default UA | 403 blocked |
| Zotero HTTP request with custom `User-Agent` header | silently ignored (Gecko forbidden header) |
| `curl` with browser UA (Chrome) | 200, PDF served |
| `curl` with browser UA **plus** `Accept-Language` header | **403 blocked** |

The script shells out to `curl` with a Chrome User-Agent and *no*
`Accept-Language` header. That combination is what makes the download work.

---

## Tool 2: `refs_from_pdf.py` — reference extractor

Takes any article PDF, locates the references block, and for every citation:

1. If it has a DOI → queries Crossref directly for clean metadata.
2. If not → parses the citation format (Harvard/Elsevier, Vancouver, and the
   Thieme variant with year outside parentheses) and falls back to a Crossref
   title search to find the real DOI.

Generates `.bib` and `.ris` files ready for Zotero/Mendeley, or imports the
references straight into a Zotero collection.

### Requirements

- Python 3.8+
- `pymupdf` (`fitz`) for PDF text extraction: `pip install pymupdf`
- Network access to `api.crossref.org`

### Usage

```bash
# Extract references to .bib + .ris next to the PDF
python3 refs_from_pdf.py articulo.pdf

# Import directly into a Zotero collection (closes Zotero, writes DB, reopens)
python3 refs_from_pdf.py articulo.pdf --zotero "NPWT / Presión Negativa"

# Options
python3 refs_from_pdf.py articulo.pdf --out salida --limite 50 --verbose
```

### Supported citation formats

- **Harvard/Elsevier**: `Autor, A., Autor, B., 1999. Titulo. Revista vol(núm), págs.`
- **Vancouver**: `Apellido AA, et al (2002) Titulo. Revista vol(núm): págs`
- **Vancouver numbered (Thieme)**: `12 Autor A. Titulo. Revista año;vol(issue):págs`
  (leading citation number is stripped automatically)

Every citation is enriched via Crossref so the DOI is real and the metadata is
clean — the script never guesses a DOI.

### Zotero import

`--zotero "Collection Name"` closes Zotero, opens the SQLite database, creates
each reference as a `journalArticle` item (with authors, journal, year,
volume, issue, pages and DOI), adds it to the named collection, and commits.
The collection must already exist. Restart Zotero to see the items.

---

## Zotero 9 schema notes

Zotero 9's database schema differs from older versions in ways that break
naive inserts:

- `itemAttachments.path` stores `storage:<filename>` — the old `filename`
  column is gone, and there is no `version` column.
- Filenames are sanitized (`/ \ : * ? " < > |` become `_`) so titles with
  slashes don't break storage paths.
- Attachment items use `itemTypeID = 14` and link to their parent via
  `parentItemID`.
- Items in `deletedItems` are hidden from the UI — both tools skip them.

## Privacy

The tools only read article metadata (titles, DOIs) and download PDFs. They
upload nothing, read no personal data, and contain no tokens or credentials.
The Crossref User-Agent in `refs_from_pdf.py` uses a placeholder email —
replace it with your own if you want Crossref to be able to contact you about
heavy usage. Use these tools at your own discretion regarding copyright in
your jurisdiction.

## License

MIT

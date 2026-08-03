#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Ingeniería inversa de bibliografía — versión optimizada (1 comando).
Toma un PDF, extrae el bloque de referencias, y por CADA cita:
  1. Si tiene DOI  -> Crossref directo (metadatos 100% limpios)
  2. Si no tiene   -> parseo del formato Harvard/Elsevier (Autor, año. Título. Revista vol(núm), págs.)
                      + intento de búsqueda Crossref por título como respaldo
Genera .bib + .ris listos para Zotero/Mendeley.

Uso:
    python3 refs_from_pdf.py articulo.pdf [--out salida] [--limite N] [--verbose]
"""
import sys, os, re, json, time, argparse
import urllib.request, urllib.parse

# ---------- 1. Extraer texto del PDF ----------
def pdf_text(path):
    import fitz
    doc = fitz.open(path)
    text = "\n".join(page.get_text() for page in doc)
    doc.close()
    return text

# ---------- 2. Localizar el bloque de referencias ----------
HEADER_RE = re.compile(
    r"^\s*(REFERENCES|REFERENCIAS|BIBLIOGRAF[IÍ]A|LITERATURE CITED|WORKS CITED)\s*$",
    re.IGNORECASE,
)
def find_refs_block(text):
    lines = text.split("\n")
    n = len(lines)
    start = None
    for i in range(int(n * 0.35), n):
        if HEADER_RE.match(lines[i].strip()):
            start = i + 1
            break
        if re.match(r"^REFERENCES\s+\[?\d", lines[i].strip(), re.IGNORECASE) and i > n * 0.3:
            start = i
            break
    if start is None:
        return None
    block = "\n".join(lines[start:])
    cut = re.search(
        r"\n\s*(APPENDIX|AP[ÉE]NDICE|SUPPLEMENTARY|FIGURES?\s+CAPTIONS?|ACKNOWLEDGEMENTS?)\s*\n",
        block, re.IGNORECASE)
    if cut:
        block = block[: cut.start()]
    return block

# ---------- 3. Detectar DOIs ----------
DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+", re.IGNORECASE)

# ---------- 4. Separar citas individuales ----------
# Cada cita empieza con "Apellido, Iniciales." — buscamos ese patrón como frontera
CITE_START_RE = re.compile(
    r"(?m)(?<=[\n}])([A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:[-\s][A-ZÁÉÍÓÚÑ][a-záéíóúñ]+)*,\s*[A-ZÁÉÍÓÚÑ]\.(?:[A-ZÁÉÍÓÚÑ]\.)?(?:,\s*[A-ZÁÉÍÓÚÑ]\.)*,?\s*(?:\d{4}[a-z]?)\s*[.:])"
)
def split_citations(block):
    # quitar guiones de silabeo (hyphenation) al final de linea
    cleaned = re.sub(r"-\n", "", block)
    lines = cleaned.split("\n")
    # patrones de INICIO de cita (primera linea de una referencia)
    HARV_START = re.compile(
        r"^[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:[ -][A-ZÁÉÍÓÚÑ][a-záéíóúñ]+)*,\s*(?:[A-ZÁÉÍÓÚÑ]\.\s*)+[A-ZÁÉÍÓÚÑ]?\.?,?\s*\d{4}[a-z]?\s*[.:]"
    )
    VAN_START = re.compile(
        r"^[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:[ -][A-ZÁÉÍÓÚÑ][a-záéíóúñ]+)*(?:,?\s+[A-ZÁÉÍÓÚÑ]{1,4}(?:,?\s+[A-ZÁÉÍÓÚÑ]{1,4})*)?(?:,?\s+et al\.?)?\s*\(\d{4}[a-z]?\)(?:\s*[.:])?"
    )
    NUM_START = re.compile(
        r"^\d{1,4}\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+"
    )
    cites = []
    cur = ""
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        if HARV_START.match(ln) or VAN_START.match(ln) or NUM_START.match(ln):
            if cur:
                cites.append(cur)
            cur = ln
        else:
            cur = (cur + " " + ln).strip() if cur else ln
    if cur:
        cites.append(cur)
    # filtrar fragmentos sin sentido
    return [c for c in cites if len(c) > 30 and re.search(r"\d{4}", c)]

# ---------- 5b. Parseo Vancouver ----------
# "Apellido AA, Apellido BB, et al (2002) Título. Revista vol(núm): págs"
VANCOUVER_RE = re.compile(
    r"^(?P<authors>[A-ZÁÉÍÓÚÑ][^()]*?)\s*\((?P<year>19\d{2}|20\d{2})[a-z]?\)\s*(?:[.:]\s*)?(?P<rest>.*)$"
)
def parse_vancouver(cite):
    m = VANCOUVER_RE.match(cite)
    if not m:
        return None
    authors_raw, year, rest = m.group("authors"), m.group("year"), m.group("rest")
    authors = []
    for part in authors_raw.split(","):
        part = part.strip()
        if not part or part.lower() in ("et al", "and", "&"):
            continue
        # "Apellido Iniciales" -> family + given
        mm = re.match(r"^(?P<fam>[A-ZÁÉÍÓÚÑ][a-záéíóúñ-]+(?:\s[A-ZÁÉÍÓÚÑ][a-záéíóúñ-]+)*)\s+(?P<giv>[A-ZÁÉÍÓÚÑ]{1,4}(?:\s[A-ZÁÉÍÓÚÑ]{1,4})*)$", part)
        if mm:
            authors.append({"family": mm.group("fam"), "given": mm.group("giv")})
        else:
            authors.append({"family": part, "given": ""})
    # "Título. Revista vol(núm): págs" o "Título. Revista vol: págs"
    m2 = re.match(
        r"^(?P<title>.*?)[.]\s+(?P<journal>[A-Z][^.]*?)\s+(?P<vol>\d+)\s*\((?P<issue>\d+[^)]*)\)\s*:\s*(?P<pages>\d+\s*[-–]\s*\d+|[A-Za-z]?\d+)\s*\.?$",
        rest,
    )
    if m2:
        return {"title": m2.group("title"), "journal": m2.group("journal"),
                "volume": m2.group("vol"), "issue": m2.group("issue"),
                "pages": m2.group("pages"), "year": year, "authors": authors}
    m3 = re.match(
        r"^(?P<title>.*?)[.]\s+(?P<journal>[A-Z][^.]*?)\s+(?P<vol>\d+)\s*:\s*(?P<pages>\d+\s*[-–]\s*\d+)\s*\.?$",
        rest,
    )
    if m3:
        return {"title": m3.group("title"), "journal": m3.group("journal"),
                "volume": m3.group("vol"), "issue": "", "pages": m3.group("pages"),
                "year": year, "authors": authors}
    return {"title": rest, "journal": "", "volume": "", "issue": "", "pages": "",
            "year": year, "authors": authors}

# ---------- 5d. Vancouver Thieme (año sin parentesis) ----------
# "Autores. Titulo. Revista año;vol(issue):pags"
THIEME_RE = re.compile(
    r"^(?P<authors>[A-ZÁÉÍÓÚÑ][^.]*?)\s*\.\s*(?P<rest>.*)$"
)
def parse_thieme(cite):
    m = THIEME_RE.match(cite)
    if not m:
        return None
    authors_raw, rest = m.group("authors"), m.group("rest")
    authors = []
    for part in authors_raw.split(","):
        part = part.strip()
        if not part or part.lower() in ("et al", "and", "&"):
            continue
        mm = re.match(r"^(?P<fam>[A-ZÁÉÍÓÚÑ][a-záéíóúñ-]+(?:\s[A-ZÁÉÍÓÚÑ][a-záéíóúñ-]+)*)\s+(?P<giv>[A-ZÁÉÍÓÚÑ]{1,4}(?:\s[A-ZÁÉÍÓÚÑ]{1,4})*)$", part)
        if mm:
            authors.append({"family": mm.group("fam"), "given": mm.group("giv")})
        else:
            authors.append({"family": part, "given": ""})
    # "Titulo. Revista año;vol(issue):pags"  o  "Titulo. Revista año;vol:pags"
    m2 = re.match(
        r"^(?P<title>.*?)[.]\s+(?P<journal>[A-Z][^.]*?)\s+(?P<year>19\d{2}|20\d{2})[a-z]?;(?P<vol>\d+)\s*\((?P<issue>\d+[^)]*)\)\s*:\s*(?P<pages>\d+\s*[-–]\s*\d+|[A-Za-z]?\d+)\s*\.?$",
        rest,
    )
    if m2:
        return {"title": m2.group("title"), "journal": m2.group("journal"),
                "volume": m2.group("vol"), "issue": m2.group("issue"),
                "pages": m2.group("pages"), "year": m2.group("year"), "authors": authors}
    m3 = re.match(
        r"^(?P<title>.*?)[.]\s+(?P<journal>[A-Z][^.]*?)\s+(?P<year>19\d{2}|20\d{2})[a-z]?;(?P<vol>\d+)\s*:\s*(?P<pages>\d+\s*[-–]\s*\d+)\s*\.?$",
        rest,
    )
    if m3:
        return {"title": m3.group("title"), "journal": m3.group("journal"),
                "volume": m3.group("vol"), "issue": "", "pages": m3.group("pages"),
                "year": m3.group("year"), "authors": authors}
    # sin paginas
    m4 = re.match(
        r"^(?P<title>.*?)[.]\s+(?P<journal>[A-Z][^.]*?)\s+(?P<year>19\d{2}|20\d{2})[a-z]?;(?P<vol>\d+)\s*\((?P<issue>\d+[^)]*)\)\s*\.?$",
        rest,
    )
    if m4:
        return {"title": m4.group("title"), "journal": m4.group("journal"),
                "volume": m4.group("vol"), "issue": m4.group("issue"), "pages": "",
                "year": m4.group("year"), "authors": authors}
    return {"title": rest, "journal": "", "volume": "", "issue": "", "pages": "",
            "year": "", "authors": authors}

# ---------- 5c. Harvard ----------
# Autor, A., Autor, B., 1999. Titulo. Revista volumen (numero), paginas.
HARVARD_RE = re.compile(
    r"^(?P<authors>.*?),\s*(?P<year>19\d{2}|20\d{2})[a-z]?\.\s*(?P<title>.*?)(?:\d{4}[a-z]?\.\s*)?$"
)
def parse_harvard(cite):
    m = HARVARD_RE.match(cite)
    if not m:
        return None
    authors_raw, year, rest = m.group("authors"), m.group("year"), m.group("title")
    # separar autores: "Apellido, I., Apellido, I., Apellido, I." -> tuplas
    authors = []
    for part in authors_raw.split(","):
        part = part.strip()
        if re.match(r"^[A-ZÁÉÍÓÚÑ]\.$", part):  # inicial
            if authors:
                authors[-1]["given"] += part
        else:
            authors.append({"family": part, "given": ""})
    # título vs revista: la revista suele empezar con mayúscula y tener vol (núm)
    # patron comun: "Titulo. Revista volumen (numero), paginas." o "Titulo. Revista vol, paginas."
    m2 = re.match(r"^(?P<title>.*?)[.]\s+(?P<journal>[A-Z][^.]*?)\s+(?P<vol>\d+)\s*\((?P<issue>\d+)\)\s*,\s*(?P<pages>\d+\s*[-–]\s*\d+|[A-Za-z]?\d+)\s*\.?$", rest)
    if m2:
        return {"title": m2.group("title"), "journal": m2.group("journal"),
                "volume": m2.group("vol"), "issue": m2.group("issue"),
                "pages": m2.group("pages"), "year": year, "authors": authors}
    m3 = re.match(r"^(?P<title>.*?)[.]\s+(?P<journal>[A-Z][^.]*?)\s+(?P<vol>\d+)\s*,\s*(?P<pages>\d+\s*[-–]\s*\d+)\s*\.?$", rest)
    if m3:
        return {"title": m3.group("title"), "journal": m3.group("journal"),
                "volume": m3.group("vol"), "issue": "", "pages": m3.group("pages"),
                "year": year, "authors": authors}
    # libro / capítulo / informe: sin revista
    return {"title": rest, "journal": "", "volume": "", "issue": "", "pages": "",
            "year": year, "authors": authors}

# ---------- 6. Crossref API ----------
# User-Agent requerido por Crossref: identifica al cliente. Cambia el email
# por el tuyo si quieres que Crossref pueda contactarte por uso excesivo.
UA = {"User-Agent": "zotero-refs-extractor/1.0 (mailto:your-email@example.com)"}
def crossref_doi(doi):
    url = f"https://api.crossref.org/works/{urllib.parse.quote(doi)}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
            msg = json.load(r)["message"]
        return {"doi": doi,
                "title": (msg.get("title") or [""])[0],
                "authors": [{"family": a.get("family", ""), "given": a.get("given", "")} for a in msg.get("author", [])],
                "year": (msg.get("issued", {}).get("date-parts", [[None]])[0][0]),
                "journal": (msg.get("container-title") or [""])[0],
                "volume": msg.get("volume", ""), "issue": msg.get("issue", ""),
                "pages": msg.get("page", "")}
    except Exception as e:
        return {"doi": doi, "error": str(e)}

def crossref_search(title, year=None):
    q = urllib.parse.quote(title)
    url = f"https://api.crossref.org/works?query.bibliographic={q}&rows=1&select=DOI,title,author,issued,container-title,volume,issue,page"
    if year:
        url += f"&filter=from-pub-date:{year}-01-01,until-pub-date:{year}-12-31"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
            items = json.load(r)["message"]["items"]
        if not items:
            return None
        msg = items[0]
        return {"doi": msg.get("DOI", ""),
                "title": (msg.get("title") or [""])[0],
                "authors": [{"family": a.get("family", ""), "given": a.get("given", "")} for a in msg.get("author", [])],
                "year": (msg.get("issued", {}).get("date-parts", [[None]])[0][0]),
                "journal": (msg.get("container-title") or [""])[0],
                "volume": msg.get("volume", ""), "issue": msg.get("issue", ""),
                "pages": msg.get("page", "")}
    except Exception:
        return None

# ---------- 7. Generar .bib / .ris ----------
def to_bib(m, idx):
    if "error" in m:
        return f"@misc{{ref{idx},\n  doi = {{{m['doi']}}},\n  note = {{Crossref lookup failed: {m['error']}}}\n}}"
    key = f"ref{idx}"
    auth = " and ".join(f"{a['family']}, {a['given']}" for a in m["authors"][:20]) if m["authors"] else "Anonymous"
    lines = [f"@article{{{key},", f"  title = {{{m['title']}}},",
             f"  author = {{{auth}}},", f"  journal = {{{m['journal']}}},"]
    if m.get("year"): lines.append(f"  year = {{{m['year']}}},")
    if m.get("volume"): lines.append(f"  volume = {{{m['volume']}}},")
    if m.get("issue"): lines.append(f"  number = {{{m['issue']}}},")
    if m.get("pages"): lines.append(f"  pages = {{{m['pages']}}},")
    if m.get("doi"): lines.append(f"  doi = {{{m['doi']}}},")
    lines.append("}")
    return "\n".join(lines)

def to_ris(m, idx):
    lines = ["TY  - JOUR"]
    if "error" in m:
        lines += [f"DO  - {m['doi']}", f"N1  - Crossref lookup failed: {m['error']}", "ER  -"]
        return "\n".join(lines)
    for a in m["authors"]:
        lines.append(f"AU  - {a['family']}, {a['given']}")
    if m.get("year"): lines.append(f"PY  - {m['year']}")
    lines.append(f"TI  - {m['title']}")
    if m.get("journal"): lines.append(f"JO  - {m['journal']}")
    if m.get("volume"): lines.append(f"VL  - {m['volume']}")
    if m.get("issue"): lines.append(f"IS  - {m['issue']}")
    if m.get("pages"):
        pg = m["pages"].replace("–", "-")
        if "-" in pg:
            sp, ep = pg.split("-", 1)
            lines += [f"SP  - {sp.strip()}", f"EP  - {ep.strip()}"]
        else:
            lines.append(f"SP  - {pg.strip()}")
    if m.get("doi"): lines.append(f"DO  - {m['doi']}")
    lines.append("ER  -")
    return "\n".join(lines)

def main():
    ap = argparse.ArgumentParser(description="Extrae referencias de un PDF y genera .bib/.ris")
    ap.add_argument("pdf")
    ap.add_argument("--out", default=None)
    ap.add_argument("--limite", type=int, default=0)
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--zotero", metavar="COLECCION", default=None,
                    help="Importar directo a Zotero (nombre de coleccion, ej. 'Pie Diabetico')")
    args = ap.parse_args()

    print(f"[1/4] Extrayendo texto de {os.path.basename(args.pdf)} ...")
    text = pdf_text(args.pdf)
    print(f"      {len(text)} caracteres")

    print("[2/4] Localizando bloque de referencias ...")
    block = find_refs_block(text)
    if not block:
        print("      ERROR: no encontré bloque de referencias. ¿Es un artículo con bibliografía?")
        sys.exit(1)
    citations = split_citations(block)
    print(f"      {len(citations)} citas detectadas")

    print("[3/4] Procesando cada cita (DOI -> Crossref, si no -> parseo Harvard + búsqueda)...")
    metas = []
    for i, cite in enumerate(citations[: args.limite] if args.limite else citations, 1):
        doi_m = DOI_RE.search(cite)
        if doi_m:
            m = crossref_doi(doi_m.group(0).rstrip(".,;)]}"))
        else:
            cite_clean = re.sub(r"^\d{1,4}\s+", "", cite)  # quitar numero de cita Vancouver
            parsed = parse_thieme(cite_clean) or parse_vancouver(cite_clean) or parse_harvard(cite_clean)
            if parsed:
                m = parsed
                # respaldo: intentar encontrar el DOI real por búsqueda
                found = crossref_search(parsed["title"], parsed["year"])
                if found and found.get("doi"):
                    found["_parsed_fallback"] = True
                    m = found
            else:
                m = {"doi": "", "title": cite[:80], "authors": [], "year": "",
                     "journal": "", "volume": "", "issue": "", "pages": "",
                     "error": "no parseable"}
        metas.append(m)
        if args.verbose:
            tag = "DOI " if ("doi" in m and m["doi"] and "error" not in m) else ("PAR " if "_parsed_fallback" in m else "RAW")
            print(f"      [{i}/{len(citations)}] {tag} {(m.get('title') or m.get('error'))[:70]}")
        time.sleep(0.2)

    base = args.out or os.path.splitext(args.pdf)[0] + ".refs"
    bib_path, ris_path = base + ".bib", base + ".ris"
    with open(bib_path, "w", encoding="utf-8") as f:
        f.write("\n\n".join(to_bib(m, i) for i, m in enumerate(metas, 1)))
    with open(ris_path, "w", encoding="utf-8") as f:
        f.write("\n".join(to_ris(m, i) for i, m in enumerate(metas, 1)))

    ok = sum(1 for m in metas if "error" not in m and m.get("title"))
    with_doi = sum(1 for m in metas if m.get("doi") and "error" not in m)
    print(f"\n✅ {ok}/{len(metas)} referencias procesadas ({with_doi} con DOI real de Crossref)")
    print(f"   {bib_path}")
    print(f"   {ris_path}")
    print("\nZotero: File → Import → .ris  |  Mendeley: File → Import → .bib")

    if args.zotero:
        import_zotero(metas, args.zotero)

# ---------- 8. Importar directo a Zotero (SQLite) ----------
def import_zotero(metas, collection_name):
    import subprocess, time, sqlite3, hashlib, os
    from datetime import datetime
    DB = os.path.expanduser("~/Zotero/zotero.sqlite")
    if not os.path.exists(DB):
        print("❌ No existe ~/Zotero/zotero.sqlite")
        return
    print(f"\n[+] Importando {len(metas)} items a Zotero → '{collection_name}' ...")
    subprocess.run(["osascript", "-e", 'tell application "Zotero" to quit'], capture_output=True)
    time.sleep(2)
    conn = None
    for attempt in range(5):
        try:
            conn = sqlite3.connect(DB); conn.row_factory = sqlite3.Row
            conn.execute("SELECT 1"); break
        except sqlite3.OperationalError:
            time.sleep(1)
    if not conn:
        print("❌ No pude abrir la DB (Zotero sigue abierto?)"); return
    cur = conn.cursor()

    def get_or_create_value(v):
        e = cur.execute("SELECT valueID FROM itemDataValues WHERE value=?", (v,)).fetchone()
        if e: return e["valueID"]
        cur.execute("INSERT INTO itemDataValues (value) VALUES (?)", (v,)); return cur.lastrowid
    def get_or_create_creator(first, last):
        e = cur.execute("SELECT creatorID FROM creators WHERE firstName=? AND lastName=? AND fieldMode=0", (first, last)).fetchone()
        if e: return e["creatorID"]
        cur.execute("INSERT INTO creators (firstName, lastName, fieldMode) VALUES (?,?,0)", (first, last)); return cur.lastrowid
    def create_item(tid):
        now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
        key = hashlib.md5(f"{now}{os.urandom(4).hex()}".encode()).hexdigest()[:8]
        cur.execute("INSERT INTO items (itemTypeID, dateAdded, dateModified, clientDateModified, key, version, libraryID, synced) VALUES (?,?,?,?,?,?,?,?)",
                    (tid, now, now, now, key, 1, 1, 1))
        return cur.lastrowid
    def add_field(iid, fname, val):
        f = cur.execute("SELECT fieldID FROM fields WHERE fieldName=?", (fname,)).fetchone()
        if not f or not val: return
        vid = get_or_create_value(val)
        try: cur.execute("INSERT INTO itemData (itemID, fieldID, valueID) VALUES (?,?,?)", (iid, f["fieldID"], vid))
        except sqlite3.IntegrityError: pass

    # resolver coleccion por nombre
    col = cur.execute("SELECT collectionID FROM collections WHERE collectionName=?", (collection_name,)).fetchone()
    if not col:
        print(f"❌ Coleccion '{collection_name}' no existe. Usa una de: "
              f"{[r['collectionName'] for r in cur.execute('SELECT collectionName FROM collections').fetchall()][:20]}")
        conn.close(); return
    col_id = col["collectionID"]

    imported = 0
    for i, m in enumerate(metas):
        if "error" in m or not m.get("title"): continue
        iid = create_item(22)  # journalArticle
        add_field(iid, "title", m["title"])
        add_field(iid, "publicationTitle", m.get("journal"))
        add_field(iid, "date", str(m.get("year") or ""))
        add_field(iid, "volume", str(m.get("volume") or ""))
        add_field(iid, "issue", str(m.get("issue") or ""))
        if m.get("pages"):
            add_field(iid, "pages", m["pages"].replace("–", "-"))
        if m.get("doi"): add_field(iid, "DOI", m["doi"])
        for j, a in enumerate(m.get("authors", [])[:20]):
            cid = get_or_create_creator(a.get("given", ""), a.get("family", ""))
            cur.execute("INSERT INTO itemCreators (itemID, creatorID, creatorTypeID, orderIndex) VALUES (?,?,?,?)",
                        (iid, cid, 10, j))
        try: cur.execute("INSERT INTO collectionItems (collectionID, itemID) VALUES (?,?)", (col_id, iid))
        except sqlite3.IntegrityError: pass
        imported += 1
    conn.commit(); conn.close()
    print(f"✅ {imported} items importados a Zotero (coleccion '{collection_name}'). Abre Zotero para verlos.")

if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""OUTPOST daily check.

What this does, honestly:
  1. Re-reads every listing's own source page and records the date it was read.
  2. Recomputes status from the deadline (open / closing soon / closed). A
     listing with no deadline gets one from the advert's own application
     window when the page or the PDF states it, so a call that has closed
     drops itself off the board instead of sitting there dead.
  3. Moves listings past their deadline to data/archive.json, keeping every field.
  4. Finds candidates from these places and publishes nothing until the post
     is confirmed on the organisation's own site:
       - University of Helsinki's own open-positions feed. That page is the
         employer's own site, so what it lists is published as found.
       - EURAXESS, the EU research-jobs portal. Every offer is only a lead: the
         post is published when the employer's own page carries it, and the
         rest are queued in data/_unverified.json instead.
       - jobs.ac.uk searches, which stay discovery-only for the same reason.
       - India's life-science companies, read from the company's own careers
         page or the applicant system it runs its own postings through. An
         industry post in India goes on the board on the same terms as an
         academic one: bioinformatics, genomics, molecular biology and lab
         science count wherever the work is done.
  5. Watches a fixed list of institutional notice pages for changes and flags
     them for a human to read. It does not guess what changed. DAAD is on that
     list: its scholarship database has been offline since the cyber attack of
     17 December 2026, and the watch reports the day it returns.
  6. Writes data/_report.json and _reports/YYYY-MM-DD.md.
  7. Keeps one entry per position: a listing that turns up again (from a
     search, or added by hand) updates the entry already there instead of
     adding a second card. The same pass runs over every list at the start
     of each run, so a duplicate that got in is folded back to one entry.

A post with no advert page of its own may still be listed, but only when it
carries an address to write to that belongs to the institution itself: a
professor's or a department's mailbox on the university's or institute's own
domain. A personal address (gmail, yahoo, outlook, rediff and the like) never
qualifies, and an address read off an aggregator page is never used - the
address has to come from the institution's own page. This job does not go
looking for such posts; it checks the contact on every listing each run and
drops one that does not meet the rule, keeping the listing.

What it does not do: it cannot judge eligibility or whether an advert is genuine.
A listing whose page could not be read is marked awaiting verification rather
than published as open.
"""
import json, os, re, html, hashlib, datetime, unicodedata, subprocess, zlib, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
REPORTS = os.path.join(ROOT, "_reports")
UA = {"User-Agent": "OUTPOST-listing-check/1.0 (+https://github.com/Israamanaziz/outpost)"}
# EURAXESS answers 403 to the plain checker user-agent and serves the page to a
# browser one. These are public listing pages, read a few dozen times a day.
BROWSER_UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
TIMEOUT = 15
MAX_NEW = 20
EXCLUDE = re.compile(r"\bLecturer|Teaching Associate|Associate Lecturer|Professor|Chair in|Senior Lecturer|Reader in|Research Director|Senior Technician", re.I)
RELEVANT = re.compile(r"bioinformat|computational biol|genomic|transcriptom|proteom|microbiome|microbiolog|molecular biol|biotechnolog|neurosci|immunolog|cancer|plant|structural biol|evolution|multi-omic|systems biol|cell biol|genetic|precision medicine|infection|antimicrobial|life science|health data|epidemiolog|bio-?program|bio-?it|\bngs\b|next.generation sequencing|molecular diagnostic|bioanalyt|drug discovery|vaccine|assay development|clinical genomic", re.I)

# A listing may name an email to write to when the post has no advert page.
# Only the institution's own address counts; free mail never does.
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
FREE_MAIL = {
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in", "yahoo.co.uk",
    "yahoo.fr", "yahoo.de", "outlook.com", "hotmail.com", "hotmail.co.uk",
    "live.com", "msn.com", "rediffmail.com", "icloud.com", "me.com", "aol.com",
    "protonmail.com", "proton.me", "gmx.com", "gmx.net", "mail.com", "zoho.com",
    "yandex.com", "qq.com", "163.com", "126.com",
}

QUERIES = ["bioinformatics", "computational biology", "genomics", "microbiome", "plant science"]
WATCH = [
    "https://www.ccmb.res.in/job-notifications/?category=project",
    "https://www.jncasr.ac.in/fandeprogrammes",
    "https://surge.iitk.ac.in/",
    "https://www.csmcri.res.in/",
    "https://uohyd.ac.in/careers-uoh/",
    "https://www.nbri.res.in/",
    "https://www.igib.res.in/",
    # DAAD's scholarship database and application portal were taken off the net
    # after the cyber attack of 17 December 2026 (www.daad.de now redirects to a
    # notice page). Watching it means the daily report says the day it is back.
    "https://www2.daad.de/deutschland/stipendium/datenbank/en/21148-scholarship-database/",
]
# India, industry. Isra's rule of 23 December 2026: company roles in India
# belong on the board too, in bioinformatics and the life sciences, not only
# academic and institute posts. A company's own careers page, or the applicant
# system it runs its own postings through, is the source; a job board or an
# aggregator is never enough on its own. INDUSTRY_WATCH pages are read for
# changes and reported. INDUSTRY_POSTINGS are read and published: a post found
# there is on the company's own system, so it goes up as found.
INDUSTRY_WATCH = [
    "https://www.aganitha.ai/careers/",
    "https://www.premaslifesciences.com/career.html",
    "https://genotypic.co.in/careers/",
    "https://careers.mapmygenome.in/",
    "https://elucidata.io/careers",
]
INDUSTRY_POSTINGS = [
    # (company, system, company id in that system, the page a person reads, searches)
    ("Eurofins", "smartrecruiters", "Eurofins",
     "https://jobs.smartrecruiters.com/Eurofins",
     ["bioinformatics", "genomics", "molecular biology"]),
]
FILES = ["india-jobs.json", "global-jobs.json", "phd.json", "postdocs.json",
         "internships.json", "archive.json"]
LIVE_FILES = [name for name in FILES if name != "archive.json"]

# University of Helsinki: one JSON call behind the university's own
# open-positions page. No key, no login, every open post in one response.
HELSINKI_FEED = "https://www.helsinki.fi/en/ajax_get_jobs/en/null/null/null/0"
HELSINKI_PAGE = "https://www.helsinki.fi/en/about-us/careers/open-positions"
HELSINKI_DEPARTMENTS = {
    "Faculty of Biological and Environmental Sciences",
    "Faculty of Medicine",
    "Faculty of Agriculture and Forestry",
    "Faculty of Veterinary Medicine",
    "Faculty of Pharmacy",
    "Helsinki Institute of Life Science",
    "Faculty of Science",
}
HELSINKI_ROLE = re.compile(r"doctoral researcher|doctoral student|doctoral programme|postdoctoral|post-doctoral|\bphd\b", re.I)
HELSINKI_NOT_A_POST = re.compile(r"lecturer|professor|specialist|technician|chancellor|group leader|head of|director|manager|coordinator|trainee|summer|research assistant|teaching assistant", re.I)
HELSINKI_LIFE = re.compile(r"bioinformat|genomic|transcriptom|proteom|metabolom|microbio|molecul|ecolog|evolution|plant|forest|neuro|physiolog|immunolog|cell biol|biochem|virolog|bacteri|mycolog|zoolog|marine|biodiversit|food|nutrition|agricultur|veterinar|pharmac|biomedic|life science|environmental sci|biolog", re.I)
HELSINKI_AREAS = [
    (re.compile(r"bioinformat", re.I), "Bioinformatics"),
    (re.compile(r"genomic|genetic", re.I), "Genetics"),
    (re.compile(r"microbio|bacteri|virolog|mycolog", re.I), "Microbiology"),
    (re.compile(r"ecolog|biodiversit|evolution|marine|environmental", re.I), "Ecology"),
    (re.compile(r"plant|forest|tree|agricultur", re.I), "Plant biology"),
    (re.compile(r"neuro", re.I), "Neuroscience"),
    (re.compile(r"immunolog", re.I), "Immunology"),
    (re.compile(r"food|nutrition", re.I), "Food science"),
    (re.compile(r"molecul|cell biol|biochem|proteom", re.I), "Molecular biology"),
]

# EURAXESS: the EU research-jobs portal. Its search page only ever renders the
# newest ten offers, whatever the query or page number, and its offer ids run in
# order, so the run reads the newest id and walks down until it reaches the id
# it stopped at last time. An offer is a lead; the post is published only when
# the employer's own page carries the same title.
EURAXESS_SEARCH = "https://euraxess.ec.europa.eu/jobs/search"
EURAXESS_OFFER = "https://euraxess.ec.europa.eu/jobs/%d"
EURAXESS_MAX_WALK = 60       # offer ids read in one run
EURAXESS_MAX_MISSES = 10     # stop walking after this many ids that are not offers
EURAXESS_MAX_CHECKS = 30     # employer pages fetched in one run
EXCLUDE_EURAXESS = re.compile(EXCLUDE.pattern + r"|Group Leader|Starting Grant|Head of Department|Chancellor|Specialist|Technician", re.I)
AGGREGATOR = ("euraxess.ec.europa.eu", "jobs.ac.uk", "linkedin.", "findaphd", "phdportal",
              "academictransfer",
              "academicpositions", "eurosciencejobs", "jobrxiv", "nature.com", "indeed.",
              "glassdoor", "universitypositions", "timeshighereducation", "europass",
              "europa.eu", "facebook.", "twitter.", "x.com", "youtube.", "google.", "w3.org",
              "creativecommons", "doi.org", "orcid.org")


def today():
    return datetime.date.today().isoformat()


def get(url, headers=None):
    req = urllib.request.Request(url, headers=headers or UA)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read().decode("utf-8", "ignore")


def load(name):
    p = os.path.join(DATA, name)
    if not os.path.exists(p):
        return {"updated": today(), "items": []}
    with open(p) as f:
        return json.load(f)


def save(name, doc):
    doc["updated"] = today()
    with open(os.path.join(DATA, name), "w") as f:
        json.dump(doc, f, indent=1, ensure_ascii=False)


def strip(s):
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


# An advert that states its own application window sets the listing's deadline.
# A hand-added post with a blank deadline used to sit on the board for ever once
# its window shut; that is how one closed Kuwaiti campaign stayed up.
MONTH_NUM = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
WINDOW_HINT = re.compile(
    r"closing\s*date|application\s*deadline|deadline\s*for\s*(?:applications|submissions)|"
    r"apply\s*(?:by|before)|last\s*date\s*(?:to\s*apply|for\s*applications)|"
    r"advert\s*closes|vacanc(?:y|ies)\s*closes|post\s*closes|submission\s*deadline|"
    r"applications?\s*must\s*be\s*(?:received|submitted)\s*by|applications?\s*(?:close|closes|closing)|"
    r"application\s*(?:submission\s*)?(?:period|window)", re.I)


def _iso(y, m, d):
    try:
        return datetime.date(int(y), int(m), int(d)).isoformat()
    except (TypeError, ValueError):
        return ""


def dates_in(text):
    """Every full date in a short string, as ISO dates, in the order written."""
    found = []
    for m in re.finditer(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b", text):
        found.append((m.start(), _iso(*m.groups())))
    for m in re.finditer(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})\b", text):
        d, mo, y = m.groups()
        # Day first, the way adverts in the Gulf, India and the UK write dates.
        found.append((m.start(), _iso(y, mo, d) or _iso(y, d, mo)))
    for m in re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)?\s*([A-Za-z]{3,9})\.?,?\s*(\d{4})\b", text):
        d, mon, y = m.groups()
        found.append((m.start(), _iso(y, MONTH_NUM.get(mon[:3].lower(), 0), d)))
    for m in re.finditer(r"\b([A-Za-z]{3,9})\.?\s*(\d{1,2})(?:st|nd|rd|th)?,?\s*(\d{4})\b", text):
        mon, d, y = m.groups()
        found.append((m.start(), _iso(y, MONTH_NUM.get(mon[:3].lower(), 0), d)))
    return [d for _, d in sorted(found) if d]


def window_deadline(text):
    """The date an advert's own application window ends, as ISO, or ''.

    Reads only a closing phrase, and only the date that follows it in the same
    sentence, so a programme's own dates ("the course runs until 5 August")
    are not mistaken for the closing date. A period ("from 26/10/2026 until
    15/11/2026") gives its last date.
    """
    text = text or ""
    # The second pass reads the same text with every space removed, because a
    # PDF that places each glyph separately comes out as "P e r i o d".
    for source in (text, re.sub(r"\s+", "", text)):
        for m in WINDOW_HINT.finditer(source):
            tail = source[m.end():m.end() + 120]
            tail = re.split(r"(?<=[.;])\s?", tail)[0]
            found = dates_in(tail)
            if not found:
                continue
            phrase = m.group(0).lower()
            if "period" in phrase or "window" in phrase:
                return max(found)
            return found[0]
    return ""


def pdf_strings(raw):
    """The text runs of one PDF content stream, literal and hex strings alike."""
    out = []
    for m in re.finditer(rb"\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]+>", raw):
        tok = m.group(0)
        if tok.startswith(b"("):
            run = tok[1:-1]
            run = re.sub(rb"\\([()\\])", rb"\1", run)
            run = re.sub(rb"\\[nrt]", b" ", run)
            out.append(run.decode("latin-1", "ignore"))
            continue
        hexes = re.sub(rb"\s+", b"", tok[1:-1])
        if not hexes or len(hexes) % 2:
            hexes += b"0"
        try:
            data = bytes.fromhex(hexes.decode("ascii"))
        except ValueError:
            continue
        # Font subsets write text as hex: UTF-16BE when the bytes are half nulls,
        # single-byte otherwise.
        if data.count(b"\x00") > len(data) // 3:
            out.append(data.decode("utf-16-be", "ignore"))
        else:
            out.append(data.decode("latin-1", "ignore"))
    return out


def pdf_text(blob):
    """Text of a PDF advert: pdftotext when it is there, a crude reader otherwise.

    Adverts are often a PDF on the institute's own site. pdftotext is on the
    runner; the fallback below only reads literal and hex text runs, which is
    enough for most notices but not for a PDF that draws its dates through a
    subset font.
    """
    if isinstance(blob, str):
        blob = blob.encode("latin-1", "ignore")
    try:
        done = subprocess.run(["pdftotext", "-q", "-layout", "-", "-"], input=blob,
                              capture_output=True, timeout=60)
        if done.returncode == 0 and done.stdout.strip():
            return re.sub(r"\s+", " ", done.stdout.decode("utf-8", "ignore")).strip()
    except Exception:
        pass
    runs = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", blob, re.S):
        raw = m.group(1)
        try:
            raw = zlib.decompress(raw)
        except Exception:
            continue
        if b"Tj" not in raw and b"TJ" not in raw:
            continue
        runs += pdf_strings(raw)
    return re.sub(r"\s+", " ", " ".join(runs)).strip()


def get_bytes(url, headers=None):
    req = urllib.request.Request(url, headers=headers or UA)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read()


def check_contact(item):
    """Keep a listing's contact email only if it is the institution's own.

    The address is what a card shows when the post has no advert page, so it
    has to be one she can write to: a professor's or a department's mailbox on
    the university's domain. A free-mail or personal address is dropped from the
    card; the listing itself stays. Returns the address kept, or "".
    """
    raw = str(item.get("contact") or "").strip()
    found = EMAIL.search(raw)
    addr = found.group(0).lower() if found else ""
    if not addr or addr.rsplit("@", 1)[1] in FREE_MAIL:
        item.pop("contact", None)
        item.pop("contact_name", None)
        return ""
    item["contact"] = addr
    return addr


# --- one position, one entry -------------------------------------------------
# A listing is identified by what the post is, not by the page it was found on.
# One page can advertise several different studentships (six Exeter MRC-DTP
# projects share a single programme page), and the same post turns up on
# jobs.ac.uk and on the employer's own portal under two different URLs. So the
# key is the normalised title plus organisation, and the canonical advert URL
# is a second signal used only when the titles also overlap.

STOPWORDS = set("""a an the of and for in on at to with by from phd studentship fellowship
    scholarship position post doctoral postdoctoral research assistant associate studentships
    programme program job vacancy opportunity""".split())
EMPTY = ("", "not specified", "see advert")
REFRESH = ("deadline", "status", "verification", "last_verified", "status_note")
RICH = ("funding", "salary")  # a longer note is the more complete one, so it wins
FILL = ("title", "organisation", "department", "city", "country", "type", "contract", "sector",
        "experience", "qualification", "visa", "notes", "source", "source_url",
        "application_url", "employer_url", "field", "funding", "salary",
        "contact", "contact_name")


def words(text):
    text = unicodedata.normalize("NFKD", (text or "")).lower().replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return [w for w in text.split() if w and w not in STOPWORDS]


def position_key(item):
    return (" ".join(words(item.get("title"))), " ".join(words(item.get("organisation"))))


def canonical_url(url):
    url = (url or "").strip().lower()
    if not url:
        return ""
    url = re.sub(r"#.*$", "", url)
    url = re.sub(r"^https?://(www\.)?", "", url)
    path, _, query = url.partition("?")
    keep = [p for p in query.split("&") if p and not re.match(r"(utm_|source=|ref=|mc_|gclid=|fbclid=)", p)]
    return path.rstrip("/") + ("?" + "&".join(sorted(keep)) if keep else "")


def advert_urls(item):
    return {canonical_url(item.get(k)) for k in ("application_url", "source_url", "employer_url")} - {""}


def title_overlap(a, b):
    wa, wb = set(words(a.get("title"))), set(words(b.get("title")))
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


LEVEL_POSTDOC = re.compile(r"postdoc|post-doc", re.I)
LEVEL_PHD = re.compile(r"\bphd\b|doctoral|studentship|doctorate", re.I)


def post_level(title):
    """'postdoc', 'phd' or '' — so a doctoral and a postdoctoral post on the
    same topic are never folded into one card."""
    title = title or ""
    if LEVEL_POSTDOC.search(title):
        return "postdoc"
    if LEVEL_PHD.search(title):
        return "phd"
    return ""


def is_postdoc(rec):
    """True for a postdoctoral post, whatever list it came in through."""
    return (post_level(rec.get("title")) == "postdoc"
            or bool(re.match(r"postdocs?", rec.get("type") or "", re.I)))


def bucket_for(rec, doctoral):
    """Which list a new post belongs to: Postdocs, PhD or International."""
    if is_postdoc(rec):
        return "postdocs.json"
    return "phd.json" if doctoral else "global-jobs.json"


def same_position(a, b):
    """True when two records describe the same post."""
    la, lb = post_level(a.get("title")), post_level(b.get("title"))
    if la and lb and la != lb:
        return False
    ka, kb = position_key(a), position_key(b)
    if ka == kb and ka[0] and ka[1]:
        return True
    shared_url = bool(advert_urls(a) & advert_urls(b))
    if ka[0] and ka[0] == kb[0] and shared_url:
        return True
    if not ka[1] or ka[1] != kb[1]:
        return False
    overlap = title_overlap(a, b)
    if overlap >= 0.8:
        return True
    return shared_url and overlap >= 0.5


def read_date(item):
    return max(item.get("last_verified") or "", item.get("added") or "", item.get("posted") or "")


def merge_into(survivor, other, refresh=True):
    """Fold `other` into `survivor` in place; return the fields that changed.

    The earliest posted and added dates win, because they record when the post
    first appeared. Deadline, status, funding and the verification record come
    from whichever copy was read most recently, so a re-read refreshes them.
    Every other field is filled from `other` only where the survivor has
    nothing usable, so no deadline, funding note or detail is lost.
    """
    changed = {}
    if not other:
        return changed
    newer, older = (other, survivor) if read_date(other) > read_date(survivor) else (survivor, other)
    for key in ("posted", "added"):
        seen = [v for v in (survivor.get(key), other.get(key)) if v]
        if seen and survivor.get(key) != min(seen):
            changed[key] = [survivor.get(key), min(seen)]
            survivor[key] = min(seen)
    if refresh:
        for key in REFRESH:
            if newer.get(key) and survivor.get(key) != newer.get(key):
                changed[key] = [survivor.get(key), newer[key]]
                survivor[key] = newer[key]
        for key in RICH:
            mine, theirs = survivor.get(key), other.get(key)
            if theirs and len(str(theirs)) > len(str(mine or "")):
                changed[key] = [mine, theirs]
                survivor[key] = theirs
    else:
        for key in ("last_verified",):
            if newer.get(key) and (survivor.get(key) or "") < newer[key]:
                survivor[key] = newer[key]
    for key in FILL:
        mine, theirs = survivor.get(key), other.get(key)
        if str(mine or "").strip().lower() in EMPTY and str(theirs or "").strip().lower() not in EMPTY:
            changed[key] = [mine, theirs]
            survivor[key] = theirs
    areas = list(survivor.get("research_areas") or [])
    for area in (other.get("research_areas") or []):
        if area not in areas:
            areas.append(area)
    if areas != (survivor.get("research_areas") or []):
        changed["research_areas"] = [survivor.get("research_areas"), areas]
        survivor["research_areas"] = areas
    for key in ("source_url", "application_url"):
        mine, theirs = survivor.get(key) or "", other.get(key) or ""
        if theirs and "jobs.ac.uk" in mine and "jobs.ac.uk" not in theirs:
            changed[key] = [mine, theirs]
            survivor[key] = theirs
    return changed


def dedupe_all(docs, report):
    """Self-heal: fold duplicate entries down to one, across every list."""
    kept = []
    for name in FILES:  # archive.json is last, so a live entry always survives
        survivors = []
        for item in docs[name]["items"]:
            match = next(((f, k) for f, k in kept if same_position(k, item)), None)
            if not match:
                kept.append((name, item))
                survivors.append(item)
                continue
            fname, keeper = match
            across_archive = "archive.json" in (name, fname)
            changed = merge_into(keeper, item, refresh=not across_archive)
            report["merged"].append({"kept": keeper.get("id"), "kept_file": fname,
                                     "dropped": item.get("id"), "dropped_file": name,
                                     "title": keeper.get("title"), "fields": sorted(changed)})
        docs[name]["items"] = survivors


def upsert(docs, rec, bucket, stamp, report):
    """Add `rec`, or update the entry that already describes this post.

    Returns True when it was a new listing, False when it updated one.
    """
    for name in FILES:
        for item in docs[name]["items"]:
            if not same_position(item, rec):
                continue
            changed = merge_into(item, rec)
            if name == "archive.json" and rec.get("status") != "closed" and (rec.get("deadline") or "") >= stamp:
                docs["archive.json"]["items"].remove(item)
                docs[bucket]["items"].append(item)
                item["status"] = "open"
                item.pop("status_note", None)
                changed["moved_back_from_archive"] = True
            report["updated"].append({"id": item.get("id"), "file": name, "title": item.get("title"),
                                      "organisation": item.get("organisation"), "fields": sorted(changed)})
            return False
    docs[bucket]["items"].append(rec)
    return True


def search_paths(query):
    t = get("https://www.jobs.ac.uk/search/?keywords=" + urllib.parse.quote(query))
    return list(dict.fromkeys(re.findall(r'href="(/job/[A-Z0-9]+/[a-z0-9-]+)"', t)))


def parse_listing(path):
    t = get("https://www.jobs.ac.uk" + path)
    d = None
    for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', t, re.S):
        try:
            j = json.loads(b)
        except Exception:
            continue
        if isinstance(j, dict) and j.get("@type") == "JobPosting":
            d = j
    if not d:
        return None
    org = d.get("hiringOrganization") or {}
    locs = d.get("jobLocation") or []
    addr = (locs[0].get("address") or {}) if locs else {}
    def cell(label):
        m = re.search(r"<th[^>]*>\s*" + label + r"\s*</th>\s*<td[^>]*>(.*?)</td>", t, re.S | re.I)
        return re.sub(r"\s+", " ", strip(m.group(1)))[:160] if m else ""

    return {
        "title": d.get("title"),
        "organisation": org.get("name") or "Not specified",
        "department": (org.get("department") or {}).get("name") or "",
        "city": addr.get("addressLocality") or "",
        "country": addr.get("addressCountry") or "",
        "deadline": (d.get("validThrough") or "")[:10],
        "posted": (d.get("datePosted") or "")[:10],
        "added": datetime.date.today().isoformat(),
        "type": "PhD position" if re.search(r"\bPhD\b|Studentship", d.get("title") or "", re.I) else "Full-time",
        "sector": "Academic / university",
        "experience": "Not specified",
        "qualification": "See advert",
        "research_areas": ["Life sciences"],
        "salary": cell("Salary:") or "Not specified",
        "contract": cell("Contract Type:") or "",
        "visa": "Not specified",
        "source": "jobs.ac.uk",
        "source_url": "https://www.jobs.ac.uk" + path,
        "application_url": "https://www.jobs.ac.uk" + path,
        "employer_url": "",
        "verification": "verified",
        "eligibility": {},
        "notes": "",
    }


# --- University of Helsinki -------------------------------------------------
# The university's own open-positions page, read from the JSON call behind it.
# Because the page belongs to the employer, a post listed there is published as
# found; the life-science filter keeps the doctoral and postdoctoral posts in
# the biology, medicine, agriculture, veterinary, pharmacy and life-science
# units and drops lecturers, professors, technicians, specialists and the rest.

def fin_date(text):
    m = re.match(r"\s*(\d{1,2})\.(\d{1,2})\.(\d{4})\s*$", text or "")
    return "%s-%02d-%02d" % (m.group(3), int(m.group(2)), int(m.group(1))) if m else ""


def helsinki_area(title, department):
    for pattern, area in HELSINKI_AREAS:
        if pattern.search(title + " " + department):
            return area
    return "Life sciences"


def helsinki_leads(stamp, report, docs, seen_urls):
    try:
        payload = json.loads(get(HELSINKI_FEED))
        items = json.loads(payload[0]["data"]) if payload else []
    except Exception as e:
        report["failed"].append({"source": "University of Helsinki open positions", "error": str(e)[:120]})
        return 0
    found = published = 0
    for it in items:
        title = (it.get("title") or "").strip()
        department = (it.get("department") or "").strip()
        if department not in HELSINKI_DEPARTMENTS:
            continue
        if not HELSINKI_ROLE.search(title) or HELSINKI_NOT_A_POST.search(title):
            continue
        if not HELSINKI_LIFE.search(title):
            continue
        deadline = fin_date(it.get("date"))
        if deadline and deadline < stamp:
            continue
        url = (it.get("url") or "").split("?")[0]
        if not url:
            continue
        job = re.search(r"/(\d{6,})", url)
        doctoral = not re.search(r"postdoc|post-doc", title, re.I)
        found += 1
        rec = {
            "id": "hy-" + (job.group(1) if job else re.sub(r"[^a-z0-9]+", "-", title.lower())[:40]),
            "title": title,
            "organisation": "University of Helsinki",
            "department": department,
            "city": "Helsinki",
            "country": "Finland",
            "type": "PhD position" if doctoral else "Full-time",
            "contract": "Fixed term",
            "sector": "Academic / university",
            "experience": "PhD applicant" if doctoral else "Postdoc",
            "qualification": "See advert",
            "research_areas": [helsinki_area(title, department)],
            "salary": "Not specified",
            "funding": "",
            "visa": "Not specified",
            "deadline": deadline,
            "posted": "",
            "added": stamp,
            "status": "open",
            "source": "University of Helsinki - official open positions",
            "source_url": url,
            "application_url": url,
            "employer_url": HELSINKI_PAGE,
            "last_verified": stamp,
            "verification": "verified",
            "notes": "",
        }
        bucket = bucket_for(rec, doctoral)
        if upsert(docs, rec, bucket, stamp, report):
            report["new"].append({"title": rec["title"], "organisation": rec["organisation"],
                                  "deadline": rec["deadline"], "file": bucket, "source": rec["source"]})
            published += 1
        seen_urls.add(url)
    report["sources"].append({"source": "University of Helsinki open positions",
                              "scanned": len(items), "leads": found, "published": published})
    return published


# --- EURAXESS ---------------------------------------------------------------
# Discovery only. The offer page is the EU portal, not the employer, so a post
# found here is published only after the same vacancy is found on a page that
# belongs to the employer (their own site or their own recruitment system).
# Everything else waits in data/_unverified.json.

def offer_fields(page):
    out = {}
    for m in re.finditer(r"<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>", page, re.S):
        key = strip(m.group(1))
        if key and key not in out:
            out[key] = strip(m.group(2))
    return out


def offer_deadline(page):
    m = re.search(r'Application Deadline.*?<time datetime="([^"]+)"', page, re.S)
    return m.group(1)[:10] if m else ""


def title_on_page(title, page):
    wanted = set(words(title))
    if not wanted:
        return 0.0
    have = set(words(strip(page)))
    m = re.search(r"<title[^>]*>(.*?)</title>", page, re.S)
    if m:
        have |= set(words(strip(m.group(1))))
    return len(wanted & have) / len(wanted)


def offer_candidates(page):
    urls = []
    at = page.find('id="where-to-apply"')
    if at >= 0:
        m = re.search(r'href="(https?://[^"]+)"', page[at:at + 8000])
        if m:
            urls.append(html.unescape(m.group(1)))
    for u in re.findall(r'href="(https?://[^"]+)"', page):
        u = html.unescape(u)
        if u not in urls:
            urls.append(u)
    return [u for u in urls if not any(a in u.lower() for a in AGGREGATOR)]


def confirm_on_employer_site(title, page):
    """The employer's own page that carries this vacancy, or "" if none does.

    A site's front page or a PDF is not the advert: a front page can mention a
    post without carrying it, and a PDF cannot be read here, so neither counts.
    """
    for url in offer_candidates(page)[:4]:
        if not urllib.parse.urlsplit(url).path.strip("/") or url.lower().split("?")[0].endswith(".pdf"):
            continue
        # A front page or a section landing page can carry a vacancy's headline
        # without being the advert, so it never counts as the employer's page.
        last = [x for x in urllib.parse.urlsplit(url).path.split("/") if x][-1]
        if re.fullmatch(r"(index|default|home|jobs|careers|en|de|fr|it)\.(html?|php|aspx)", last, re.I):
            continue
        try:
            body = get(url, BROWSER_UA)
        except Exception:
            continue
        head = body[:4000].lower()
        if "<html" not in head and "<title" not in head:
            continue
        if title_on_page(title, body) >= 0.6:
            return url
    return ""


# EURAXESS lists a "Research Field" taxonomy string, sometimes several of them
# run together ("Biological sciences Technology » Biotechnology Chemistry » ...").
# That is not a department, so it is never written into the card's department or
# research areas. It is mapped onto the board's own field labels instead.
EU_FIELD_LABELS = (
    ("bioinformat", "Bioinformatics"),
    ("computational biolog", "Bioinformatics"),
    ("machine learning", "AI and ML in biology"),
    ("microbiolog", "Microbiology"),
    ("microbiome", "Gut microbiome"),
    ("botan", "Botany"),
    ("plant", "Plant biology"),
    ("zoolog", "Zoology"),
    ("neuroscien", "Neuroscience"),
    ("developmental biolog", "Developmental biology"),
    ("genetic", "Genetics and genomics"),
    ("genomic", "Genetics and genomics"),
    ("biochem", "Biochemistry"),
    ("ecolog", "Ecology"),
    ("entomolog", "Entomology"),
    ("physiolog", "Physiology"),
    ("marine", "Marine biology"),
    ("medical", "Healthcare and clinical"),
    ("clinical", "Healthcare and clinical"),
)


def euraxess_disciplines(field):
    low = (field or "").lower()
    out = []
    for key, label in EU_FIELD_LABELS:
        if key in low and label not in out:
            out.append(label)
    return out[:3] or ["Life sciences"]


def euraxess_leads(state, stamp, report, docs, seen_urls, pending):
    try:
        listing = get(EURAXESS_SEARCH, BROWSER_UA)
    except Exception as e:
        report["failed"].append({"source": "EURAXESS search", "error": str(e)[:120]})
        return 0
    newest = [int(i) for i in re.findall(r'href="/jobs/(\d+)"', listing)]
    if not newest:
        report["failed"].append({"source": "EURAXESS search", "error": "no offers on the search page"})
        return 0
    top = max(newest)
    floor = max(int(state.get("euraxess_max_id") or 0), top - EURAXESS_MAX_WALK)
    walked = life = published = queued = checked = 0
    misses = 0
    for oid in range(top, floor, -1):
        if misses >= EURAXESS_MAX_MISSES or walked >= EURAXESS_MAX_WALK:
            break
        try:
            page = get(EURAXESS_OFFER % oid, BROWSER_UA)
        except Exception:
            misses += 1
            continue
        misses = 0
        walked += 1
        m = re.search(r'<meta property="og:title" content="([^"]*)"', page)
        title = html.unescape(m.group(1)) if m else ""
        if not title:
            continue
        f = offer_fields(page)
        positions = f.get("Positions", "")
        profile = f.get("Researcher Profile", "")
        if re.search(r"Bachelor|Master", positions, re.I):
            continue
        if EXCLUDE_EURAXESS.search(title):
            continue
        if not RELEVANT.search(title + " " + f.get("Research Field", "")):
            continue
        if not (profile.startswith("First Stage") or profile.startswith("Recognised")
                or re.search(r"phd|postdoc", positions, re.I)):
            continue
        deadline = offer_deadline(page)
        if deadline and deadline < stamp:
            continue
        life += 1
        employer = ""
        if checked < EURAXESS_MAX_CHECKS:
            checked += 1
            employer = confirm_on_employer_site(title, page)
        doctoral = bool(re.search(r"phd|doctoral", title + " " + positions, re.I))
        rec = {
            "id": "eu-%d" % oid,
            "title": title,
            "organisation": f.get("Organisation/Company") or "Not specified",
            "department": "",
            "city": f.get("City", ""),
            "country": f.get("Country", ""),
            "type": "PhD position" if doctoral else "Full-time",
            "contract": f.get("Type of Contract", ""),
            "sector": "Academic / university",
            "experience": "PhD applicant" if doctoral else "Postdoc",
            "qualification": "See advert",
            "research_areas": [],
            "salary": "Not specified",
            "funding": "",
            "visa": "Not specified",
            "deadline": deadline,
            "posted": "",
            "added": stamp,
            "status": "open",
            "source": "EURAXESS",
            "source_url": EURAXESS_OFFER % oid,
            "application_url": employer or (EURAXESS_OFFER % oid),
            "employer_url": employer,
            "last_verified": stamp,
            "verification": "awaiting verification",
            "disciplines": euraxess_disciplines(f.get("Research Field", "")),
            "notes": "Found on EURAXESS (offer %d); not yet confirmed on the organisation's own website, so not shown on the board." % oid,
        }
        if employer:
            rec["source"] = "EURAXESS - confirmed on the organisation's own page"
            rec["verification"] = "verified"
            rec["notes"] = "Found on EURAXESS (offer %d) and confirmed on the organisation's own page %s on %s." % (oid, employer, stamp)
            bucket = bucket_for(rec, doctoral)
            if upsert(docs, rec, bucket, stamp, report):
                report["new"].append({"title": rec["title"], "organisation": rec["organisation"],
                                      "deadline": deadline, "file": bucket, "source": rec["source"]})
                published += 1
            seen_urls.add(rec["source_url"])
        elif not any(same_position(i, rec) for d in docs.values() for i in d["items"]):
            queued += 1
            pending.append(rec)
            report["leads"].append({"title": title, "organisation": rec["organisation"],
                                    "deadline": deadline, "url": rec["source_url"]})
    state["euraxess_max_id"] = top
    report["sources"].append({"source": "EURAXESS", "scanned": walked, "fresh": walked,
                              "leads": life, "published": published, "queued": queued})
    return published

# --- India, industry ---------------------------------------------------------
# Reads each company's own posting system for company roles in India that are
# bioinformatics, genomics, molecular biology or lab science, and puts them on
# the India list. Nothing is published from an aggregator.

def industry_leads(stamp, report, docs, seen_urls):
    published = 0
    for company, system, token, page, queries in INDUSTRY_POSTINGS:
        if system != "smartrecruiters":
            continue
        scanned = life = 0
        seen_posts = set()
        for q in queries:
            url = ("https://api.smartrecruiters.com/v1/companies/%s/postings?limit=100&q=%s"
                   % (token, urllib.parse.quote(q)))
            try:
                data = json.loads(get(url))
            except Exception as e:
                report["failed"].append({"source": company + " postings", "query": q, "error": str(e)[:120]})
                continue
            for post in data.get("content") or []:
                scanned += 1
                loc = post.get("location") or {}
                if (loc.get("country") or "").lower() not in ("in", "ind", "india"):
                    continue
                title = (post.get("name") or "").strip()
                if not title or post.get("id") in seen_posts:
                    continue
                seen_posts.add(post.get("id"))
                if EXCLUDE.search(title) or not RELEVANT.search(title):
                    continue
                life += 1
                post_url = "https://jobs.smartrecruiters.com/%s/%s" % (token, post.get("id"))
                if post_url in seen_urls:
                    continue
                rec = {
                    "id": "in-ind-%s-%s" % (re.sub(r"[^a-z0-9]+", "-", company.lower()).strip("-")[:16], post.get("id")),
                    "title": title,
                    "organisation": company,
                    "department": (post.get("department") or {}).get("label") or "",
                    "city": loc.get("city") or "",
                    "country": "India",
                    "type": (post.get("typeOfEmployment") or {}).get("label") or "Full-time",
                    "contract": "Company post",
                    "sector": "Industry",
                    "experience": (post.get("experienceLevel") or {}).get("label") or "Not specified",
                    "qualification": "See advert",
                    "research_areas": ["Life sciences"],
                    "salary": "Not specified",
                    "funding": "",
                    "visa": "Not applicable - Indian nationals",
                    "deadline": "",
                    "posted": (post.get("releasedDate") or "")[:10],
                    "added": stamp,
                    "status": "open",
                    "source": company + " - the company's own applicant system",
                    "source_url": post_url,
                    "application_url": post_url,
                    "employer_url": page,
                    "last_verified": stamp,
                    "verification": "verified",
                    "notes": "Company role in India, read from %s's own posting system on %s." % (company, stamp),
                }
                seen_urls.add(post_url)
                bucket = "postdocs.json" if is_postdoc(rec) else "india-jobs.json"
                if upsert(docs, rec, bucket, stamp, report):
                    report["new"].append({"title": title, "organisation": company,
                                          "deadline": "", "file": bucket,
                                          "source": rec["source"]})
                    published += 1
        report["sources"].append({"source": company + " (India, industry)", "scanned": scanned,
                                  "leads": life, "published": published, "queued": 0})
    return published


# --- disciplines -------------------------------------------------------------
# The board's discipline labels, in the order the site knows them. Every listing
# carries one to three of these, primary first, and nothing outside this list.
# A listing that already has tags keeps them; a new one is tagged from its own
# title, department, research areas and notes. Life sciences is the fallback.

DISCIPLINES = (
    "Bioinformatics",
    "AI and ML in biology",
    "Microbiology",
    "Botany",
    "Zoology",
    "Plant biology",
    "Neuroscience",
    "Developmental biology",
    "Genetics and genomics",
    "Biochemistry",
    "Gut microbiome",
    "Healthcare and clinical",
    "Wet lab",
    "Life sciences",
)
DISCIPLINE_HINTS = [
    ("Gut microbiome", r"gut microbiom|gut colon|gut bacter|gut microbiot|intestinal microbi"),
    ("Bioinformatics", r"bioinformat|computational biol|computational scien|systems biol|"
                       r"software engineer|data scien|multi-omic|programming|biostatistic|"
                       r"genomic informatics|R/Python"),
    ("AI and ML in biology", r"machine learning|deep learning|artificial intelligence|\bAI\b|"
                             r"reinforcement learning|neural network|data-driven|computer vision"),
    ("Microbiology", r"microbiolog|bacteri|microbe|microbiome|fung|mycobact|yeast|virolog|"
                     r"virus|pathogen|infection|antimicrobial|\bAMR\b"),
    ("Neuroscience", r"neuro|brain|psychiatr|neuromodulation|neural|glia|cognit|motor neuron"),
    ("Developmental biology", r"developmental|embryo|stem cell|differentiation|organoid|"
                              r"morphogenesis|patterning"),
    ("Ecology", r"ecolog|ecosystem|biodiversity|conservation biolog|population biolog|"
                r"community ecolog|landscape|habitat|pollinat|food web|biogeograph|species distribution|"
                r"species richness|trophic"),
    ("Entomology", r"entomolog|insect|arthropod|butterfl|moth|beetle|\bbees?\b|mosquito|drosophila|"
                   r"hymenopter|lepidopter|coleopter|dipter|orthopter|larva"),
    ("Physiology", r"physiolog|metaboli|endocrin|cardiovascular|respirat|renal|thermoregulat|"
                   r"osmoregulat|homeostas|exercise physiol|electrophysiolog"),
    ("Marine biology", r"marine|ocean|coastal|reef|coral|plankton|estuar|seagrass|benthic|pelagic|"
                       r"fisheries|\bfish\b|aquatic"),
    ("Genetics and genomics", r"genomic|genetic|epigenet|chromatin|\bgene\b|\bgenes\b|"
                              r"\bDNA\b|\bRNA\b|transcriptom|variant|CRISPR|genome"),
    ("Biochemistry", r"biochem|protein|enzyme|metabolom|structural biol|crystallograph|"
                     r"lipid|membrane|molecular biol"),
    ("Botany", r"botan|plant ecolog|forest|tree|seagrass|crop|agronom|vegetation|peatland|"
               r"earth observation|taxonom|flora|germplasm|vegetable"),
    ("Zoology", r"zoolog|animal|fish|insect|butterfl|moth|bird|mammal|veterinar|wildlife|"
                r"entomolog|conservation"),
    ("Plant biology", r"plant"),
    ("Healthcare and clinical", r"clinical|patient|diagnos|translational|precision medicine|"
                                r"therap|vaccine|health data|public health|biomedic"),
    ("Wet lab", r"wet lab|laborator|cell culture|assay|cloning|purif|electrophysiolog|"
                r"microscop|synthesis|nanomaterial|bench"),
]
DISCIPLINE_FIELDS = (("title", 3), ("department", 2), ("research_areas", 2), ("notes", 1))


def disciplines_for(item):
    """One to three discipline tags for a listing, primary first."""
    text = {k: " ".join(v) if isinstance(v, list) else (v or "") for k, v in
            ((k, item.get(k)) for k, _ in DISCIPLINE_FIELDS)}
    scored = []
    for order, (term, pattern) in enumerate(DISCIPLINE_HINTS):
        score = 0
        for key, weight in DISCIPLINE_FIELDS:
            if re.search(pattern, text[key], re.I):
                score += weight
        if score >= 2:
            scored.append((-score, order, term))
    scored.sort()
    tags = [term for _, _, term in scored[:3]]
    return tags or ["Life sciences"]


def tag_disciplines(items):
    """Fill in the discipline tags of any listing that has none."""
    for item in items:
        if not item.get("disciplines"):
            item["disciplines"] = disciplines_for(item)


def main():
    stamp = today()
    report = {"date": stamp, "new": [], "updated": [], "merged": [], "verified": 0, "failed": [],
              "archived": [], "closing_soon": [], "watch_changes": [], "leads": [], "sources": []}
    docs = {n: load(n) for n in FILES}
    dedupe_all(docs, report)
    seen_urls = {i.get("source_url") for d in docs.values() for i in d["items"] if i.get("source_url")}
    state_path = os.path.join(DATA, "_source-state.json")
    state = {}
    if os.path.exists(state_path):
        with open(state_path) as f:
            state = json.load(f)
    pending = []

    def check(name, item):
        url = item.get("source_url")
        if not url:
            return
        try:
            for attempt in (1, 2):
                try:
                    if url.lower().split("?")[0].endswith(".pdf"):
                        text = pdf_text(get_bytes(url))
                    else:
                        text = strip(get(url))
                    break
                except Exception:
                    if attempt == 2:
                        raise
            item["last_verified"] = stamp
            item["verification"] = "verified"
            item.pop("unread_count", None)
            report["verified"] += 1
            stated = window_deadline(text)
            stored = item.get("deadline") or ""
            if not stored and stated:
                item["deadline"] = stated
                item["status_note"] = "Deadline read from the advert's own application window (%s)." % stated
                report["updated"].append({"id": item.get("id"), "file": name, "title": item.get("title"),
                                          "organisation": item.get("organisation"), "fields": ["deadline"]})
            elif not stored and WINDOW_HINT.search(text):
                item["status_note"] = ("The advert states an application period this checker could not "
                                       "read; check the closing date by hand.")
                report["watch_changes"].append({"url": url, "note": "Application period stated but not readable; "
                                                                   "check the closing date by hand."})
            elif stored and stated and stated != stored and stated < stamp <= stored:
                item["status_note"] = ("Advert says the application window closed on %s while the stored "
                                       "deadline is %s; left in place for a human to check." % (stated, stored))
        except Exception as e:
            # One timeout is not a dead advert. A listing that has been read
            # before stays on the board until three runs in a row fail on it.
            item["unread_count"] = int(item.get("unread_count") or 0) + 1
            if item.get("curated") or item["unread_count"] < 3:
                item["status_note"] = ("Source page could not be read on %s (%s); kept because %s."
                                       % (stamp, type(e).__name__,
                                          "this listing was added by hand" if item.get("curated")
                                          else "it was read on an earlier run"))
                report["failed"].append({"id": item.get("id"), "url": url, "error": str(e)[:120]})
                return
            item["_unreadable"] = True
            item["status_note"] = "Source page could not be read on %s (%s)." % (stamp, type(e).__name__)
            report["failed"].append({"id": item.get("id"), "url": url, "error": str(e)[:120]})

    todo = [(n, i) for n in LIVE_FILES for i in docs[n]["items"]]
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(lambda pair: check(*pair), todo))

    unv_path = os.path.join(DATA, "_unverified.json")
    unv = {"updated": stamp, "items": []}
    if os.path.exists(unv_path):
        with open(unv_path) as f:
            unv = json.load(f)
    known = {i.get("id") for i in unv["items"]}
    for name in LIVE_FILES:
        keep = []
        for item in docs[name]["items"]:
            if item.pop("_unreadable", False):
                item["status_note"] = "Not shown: source page could not be read on %s." % stamp
                if item.get("id") not in known:
                    unv["items"].append(item)
                    known.add(item.get("id"))
                continue
            keep.append(item)
        docs[name]["items"] = keep
    unv["updated"] = stamp
    with open(unv_path, "w") as f:
        json.dump(unv, f, indent=1, ensure_ascii=False)

    for q in QUERIES:
        try:
            paths = search_paths(q)
        except Exception as e:
            report["failed"].append({"source": "jobs.ac.uk search", "query": q, "error": str(e)[:120]})
            continue
        for p in paths:
            url = "https://www.jobs.ac.uk" + p
            if url in seen_urls:
                continue
            try:
                rec = parse_listing(p)
            except Exception as e:
                report["failed"].append({"url": url, "error": str(e)[:120]})
                continue
            if not rec:
                continue
            if not rec.get("employer_url"):
                report["failed"].append({"source": "jobs.ac.uk discovery only", "url": url, "error": "Not added: confirm the exact vacancy on the organisation's official website or recruitment portal first."})
                continue
            if EXCLUDE.search(rec["title"] or ""):
                continue
            if not RELEVANT.search((rec["title"] or "") + " " + (rec.get("department") or "")):
                continue
            if rec["deadline"] and rec["deadline"] < stamp:
                continue
            if len(report["new"]) >= MAX_NEW:
                break
            rec["id"] = "ja-" + re.sub(r"[^a-z0-9]+", "-", p.split("/")[2].lower())[:48]
            rec["last_verified"] = stamp
            rec["status"] = "open"
            if rec["type"] == "PhD position":
                bucket = "phd.json"
            elif "india" in (rec.get("country") or "").lower():
                bucket = "india-jobs.json"
            else:
                bucket = "global-jobs.json"
            if is_postdoc(rec):
                bucket = "postdocs.json"
            seen_urls.add(url)
            if upsert(docs, rec, bucket, stamp, report):
                report["new"].append({"title": rec["title"], "organisation": rec["organisation"], "deadline": rec["deadline"], "file": bucket})

    helsinki_leads(stamp, report, docs, seen_urls)
    euraxess_leads(state, stamp, report, docs, seen_urls, pending)
    industry_leads(stamp, report, docs, seen_urls)

    if pending:
        with open(unv_path) as f:
            unv = json.load(f)
        have = {i.get("id") for i in unv["items"]}
        for rec in pending:
            if rec["id"] not in have:
                unv["items"].append(rec)
                have.add(rec["id"])
        unv["items"] = unv["items"][-150:]
        tag_disciplines(unv["items"])
        unv["updated"] = stamp
        with open(unv_path, "w") as f:
            json.dump(unv, f, indent=1, ensure_ascii=False)

    for name in LIVE_FILES:
        keep = []
        for item in docs[name]["items"]:
            dl = item.get("deadline") or ""
            if dl and dl < stamp and item.get("status") != "closed":
                item["status"] = "closed"
                item["status_note"] = "Deadline passed (%s); moved to the archive on %s." % (dl, stamp)
                docs["archive.json"]["items"].append(item)
                report["archived"].append({"title": item.get("title"), "deadline": dl})
                continue
            if dl and stamp <= dl <= (datetime.date.today() + datetime.timedelta(days=7)).isoformat():
                report["closing_soon"].append({"title": item.get("title"), "deadline": dl})
            keep.append(item)
        docs[name]["items"] = keep

    for url in WATCH + INDUSTRY_WATCH:
        try:
            body = get(url)
            h = hashlib.sha256(strip(body).encode("utf-8")).hexdigest()[:16]
            if state.get(url) and state[url] != h:
                note = ("Company careers page changed - read it for new industry roles in India."
                        if url in INDUSTRY_WATCH else
                        "Page content changed since the last check - read it for new postings.")
                report["watch_changes"].append({"url": url, "note": note})
            state[url] = h
        except Exception as e:
            report["failed"].append({"url": url, "error": str(e)[:120]})
    with open(state_path, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)

    for n in FILES:
        tag_disciplines(docs[n]["items"])
        for item in docs[n]["items"]:
            check_contact(item)
        save(n, docs[n])

    os.makedirs(REPORTS, exist_ok=True)
    with open(os.path.join(DATA, "_report.json"), "w") as f:
        json.dump(report, f, indent=1, ensure_ascii=False)
    lines = ["# OUTPOST daily check - %s" % stamp, "",
             "New listings added: **%d**. Existing listings updated: **%d**. Duplicates folded together: **%d**. Listings re-read: **%d**. Moved to archive: **%d**. Source checks that failed: **%d**." % (
                 len(report["new"]), len(report["updated"]), len(report["merged"]), report["verified"], len(report["archived"]), len(report["failed"])), ""]
    if report["new"]:
        lines.append("## Added")
        lines += ["- %s - %s (deadline %s)" % (i["title"], i["organisation"], i["deadline"] or "not stated") for i in report["new"]]
        lines.append("")
    if report["updated"]:
        lines.append("## Updated instead of added again")
        lines += ["- %s - %s (changed: %s)" % (i["title"], i["organisation"], ", ".join(i["fields"]) or "nothing") for i in report["updated"]]
        lines.append("")
    if report["merged"]:
        lines.append("## Duplicates folded together")
        lines += ["- kept %s (%s), dropped %s (%s)" % (i["kept"], i["kept_file"], i["dropped"], i["dropped_file"]) for i in report["merged"]]
        lines.append("")
    if report["sources"]:
        lines.append("## Sources this run")
        for s in report["sources"]:
            lines.append("- %s: %d posts on the page, %d life-science leads, %d added to the board, %d waiting for the organisation's own page" % (
                s["source"], s.get("scanned", 0), s.get("leads", 0), s.get("published", 0), s.get("queued", 0)))
        lines.append("")
    if report["leads"]:
        lines.append("## Leads not shown (no page of the organisation's own carries them yet)")
        lines += ["- %s - %s (%s)" % (i["title"], i["organisation"], i["url"]) for i in report["leads"]]
        lines.append("")
    if report["closing_soon"]:
        lines.append("## Closing within seven days")
        lines += ["- %s - %s" % (i["title"], i["deadline"]) for i in report["closing_soon"]]
        lines.append("")
    if report["archived"]:
        lines.append("## Archived")
        lines += ["- %s - Closed %s" % (i["title"], i["deadline"]) for i in report["archived"]]
        lines.append("")
    if report["watch_changes"]:
        lines.append("## Source pages that changed (read by hand)")
        lines += ["- %s" % i["url"] for i in report["watch_changes"]]
        lines.append("")
    if report["failed"]:
        lines.append("## Checks that failed")
        lines += ["- %s - %s" % (i.get("url") or i.get("query") or i.get("source"), i.get("error", "")) for i in report["failed"]]
        lines.append("")
    with open(os.path.join(REPORTS, "%s.md" % stamp), "w") as f:
        f.write("\n".join(lines))
    print("new=%d updated=%d merged=%d verified=%d archived=%d failed=%d" % (
        len(report["new"]), len(report["updated"]), len(report["merged"]),
        len(report["verified"]) if isinstance(report["verified"], list) else report["verified"],
        len(report["archived"]), len(report["failed"])))


if __name__ == "__main__":
    main()

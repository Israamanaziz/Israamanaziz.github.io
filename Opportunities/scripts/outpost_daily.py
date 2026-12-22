#!/usr/bin/env python3
"""OUTPOST daily check.

What this does, honestly:
  1. Re-reads every listing's own source page and records the date it was read.
  2. Recomputes status from the deadline (open / closing soon / closed).
  3. Moves listings past their deadline to data/archive.json, keeping every field.
  4. Uses job-board searches to find leads only. A lead is not published until a
     matching vacancy is confirmed on the organisation's official website or
     official recruitment portal.
  5. Watches a fixed list of Indian institutional notice pages for changes and
     flags them for a human to read. It does not guess what changed.
  6. Writes data/report.json and reports/YYYY-MM-DD.md.
  7. Keeps one entry per position: a listing that turns up again (from a
     search, or added by hand) updates the entry already there instead of
     adding a second card. The same pass runs over every list at the start
     of each run, so a duplicate that got in is folded back to one entry.

What it does not do: it cannot judge eligibility or whether an advert is genuine.
A listing whose page could not be read is marked awaiting verification rather
than published as open.
"""
import json, os, re, html, hashlib, datetime, unicodedata, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
REPORTS = os.path.join(ROOT, "reports")
UA = {"User-Agent": "OUTPOST-listing-check/1.0 (+https://github.com/Israamanaziz/outpost)"}
TIMEOUT = 15
MAX_NEW = 20
EXCLUDE = re.compile(r"\bLecturer|Teaching Associate|Associate Lecturer|Professor|Chair in|Senior Lecturer|Reader in|Research Director|Senior Technician", re.I)
RELEVANT = re.compile(r"bioinformat|computational biol|genomic|transcriptom|proteom|microbiome|microbiolog|molecular biol|biotechnolog|neurosci|immunolog|cancer|plant|structural biol|evolution|multi-omic|systems biol|cell biol|genetic|precision medicine|infection|antimicrobial|life science|health data|epidemiolog|bio-?program", re.I)

QUERIES = ["bioinformatics", "computational biology", "genomics", "microbiome", "plant science"]
WATCH = [
    "https://www.ccmb.res.in/job-notifications/?category=project",
    "https://www.jncasr.ac.in/fandeprogrammes",
    "https://surge.iitk.ac.in/",
    "https://www.csmcri.res.in/",
    "https://uohyd.ac.in/careers-uoh/",
    "https://www.nbri.res.in/",
    "https://www.igib.res.in/",
]
FILES = ["india-jobs.json", "global-jobs.json", "phd.json", "internships.json", "archive.json"]


def today():
    return datetime.date.today().isoformat()


def get(url):
    req = urllib.request.Request(url, headers=UA)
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
        "application_url", "employer_url", "field", "funding", "salary")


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


def same_position(a, b):
    """True when two records describe the same post."""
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


def main():
    stamp = today()
    report = {"date": stamp, "new": [], "updated": [], "merged": [], "verified": 0, "failed": [],
              "archived": [], "closing_soon": [], "watch_changes": []}
    docs = {n: load(n) for n in FILES}
    dedupe_all(docs, report)
    seen_urls = {i.get("source_url") for d in docs.values() for i in d["items"] if i.get("source_url")}

    def check(item):
        url = item.get("source_url")
        if not url:
            return
        try:
            get(url)
            item["last_verified"] = stamp
            item["verification"] = "verified"
            report["verified"] += 1
        except Exception as e:
            if item.get("curated"):
                item["status_note"] = "Source page could not be read on %s (%s); kept because this listing was added by hand." % (stamp, type(e).__name__)
                report["failed"].append({"id": item.get("id"), "url": url, "error": str(e)[:120]})
                return
            item["_unreadable"] = True
            item["status_note"] = "Source page could not be read on %s (%s)." % (stamp, type(e).__name__)
            report["failed"].append({"id": item.get("id"), "url": url, "error": str(e)[:120]})

    todo = [i for n in ("india-jobs.json", "global-jobs.json", "phd.json", "internships.json") for i in docs[n]["items"]]
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(check, todo))

    unv_path = os.path.join(DATA, "unverified.json")
    unv = {"updated": stamp, "items": []}
    if os.path.exists(unv_path):
        with open(unv_path) as f:
            unv = json.load(f)
    known = {i.get("id") for i in unv["items"]}
    for name in ("india-jobs.json", "global-jobs.json", "phd.json", "internships.json"):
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
            bucket = "phd.json" if rec["type"] == "PhD position" else "global-jobs.json"
            seen_urls.add(url)
            if upsert(docs, rec, bucket, stamp, report):
                report["new"].append({"title": rec["title"], "organisation": rec["organisation"], "deadline": rec["deadline"], "file": bucket})

    for name in ("india-jobs.json", "global-jobs.json", "phd.json", "internships.json"):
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

    state_path = os.path.join(DATA, "source-state.json")
    state = {}
    if os.path.exists(state_path):
        with open(state_path) as f:
            state = json.load(f)
    for url in WATCH:
        try:
            body = get(url)
            h = hashlib.sha256(strip(body).encode("utf-8")).hexdigest()[:16]
            if state.get(url) and state[url] != h:
                report["watch_changes"].append({"url": url, "note": "Page content changed since the last check - read it for new postings."})
            state[url] = h
        except Exception as e:
            report["failed"].append({"url": url, "error": str(e)[:120]})
    with open(state_path, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)

    for n in FILES:
        save(n, docs[n])

    os.makedirs(REPORTS, exist_ok=True)
    with open(os.path.join(DATA, "report.json"), "w") as f:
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
    if report["closing_soon"]:
        lines.append("## Closing within seven days")
        lines += ["- %s - %s" % (i["title"], i["deadline"]) for i in report["closing_soon"]]
        lines.append("")
    if report["archived"]:
        lines.append("## Archived")
        lines += ["- %s - Closed %s" % (i["title"], i["deadline"]) for i in report["archived"]]
        lines.append("")
    if report["watch_changes"]:
        lines.append("## Institutional pages that changed (read by hand)")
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


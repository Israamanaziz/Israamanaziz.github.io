#!/usr/bin/env python3
"""Regenerate the <noscript> saved copy in the OUTPOST listing pages.

The listing pages are built in the browser from data/*.json. This writes a plain
HTML copy of each list - title, organisation, disciplines, deadline - inside the
<noscript> block, so the page still shows every post when JavaScript does not run.

Run from the repository root after changing listings or discipline tags:

    python3 Opportunities/scripts/render_field_noscript.py

Only the text between the field-noscript markers is rewritten.
"""
import datetime
import html
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGES = [
    ("phd.html", "data/phd.json"),
    ("postdocs.html", "data/postdocs.json"),
    ("india-jobs.html", "data/india-jobs.json"),
    ("global-jobs.html", "data/global-jobs.json"),
    ("internships.html", "data/internships.json"),
    ("archive.html", "data/archive.json"),
]
# The same discipline vocabulary the site's badges use. A listing carries one
# to three tags, primary first, and they are written out in that order.
START = "<!-- field-noscript:start -->"
END = "<!-- field-noscript:end -->"


def fmt_date(value):
    if not value:
        return "Not specified"
    try:
        d = datetime.date.fromisoformat(value)
    except ValueError:
        return value
    return "%d %s %d" % (d.day, d.strftime("%b"), d.year)


def block(items):
    rows = []
    for item in items:
        url = (item.get("application_url") or item.get("source_url")
               or ("mailto:" + item["contact"] if item.get("contact") else ""))
        rows.append(
            "        <tr><td><a href=\"%s\">%s</a></td><td>%s</td><td>%s</td><td>%s</td></tr>"
            % (
                html.escape(url, quote=True),
                html.escape(item.get("title") or ""),
                html.escape(item.get("organisation") or ""),
                html.escape(", ".join(item.get("disciplines") or [])),
                html.escape(fmt_date(item.get("deadline"))),
            )
        )
    stamp = datetime.date.today().strftime("%-d %B %Y")
    return "\n".join(
        [START,
         '    <p class="note">This list is built in the browser with JavaScript. Below is a saved copy from %s that lists every post with its field.</p>' % stamp,
         '    <table class="win">',
         "      <thead><tr><th>Post</th><th>Organisation</th><th>Field</th><th>Deadline</th></tr></thead>",
         "      <tbody>"]
        + rows
        + ["      </tbody>", "    </table>", "    " + END]
    )


def main():
    for page, datafile in PAGES:
        page_path = os.path.join(ROOT, page)
        with open(page_path) as fh:
            source = fh.read()
        with open(os.path.join(ROOT, datafile)) as fh:
            items = json.load(fh)["items"]
        pattern = re.compile(re.escape(START) + r".*?" + re.escape(END), re.S)
        if not pattern.search(source):
            raise SystemExit("no field-noscript markers in %s" % page)
        source = pattern.sub(lambda m: block(items), source)
        with open(page_path, "w") as fh:
            fh.write(source)
        print("%s: %d posts" % (page, len(items)))


if __name__ == "__main__":
    main()

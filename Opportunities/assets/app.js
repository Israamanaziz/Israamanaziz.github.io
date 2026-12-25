/* OUTPOST front end - no dependencies. */
(function () {
  "use strict";

  var FILES = {
    india: "data/india-jobs.json",
    global: "data/global-jobs.json",
    phd: "data/phd.json",
    postdocs: "data/postdocs.json",
    internships: "data/internships.json",
    archive: "data/archive.json"
  };
  var SORTS = [
    { id: "posted-desc", label: "Posted date, newest first" },
    { id: "posted-asc", label: "Posted date, oldest first" },
    { id: "deadline-asc", label: "Deadline, soonest first" },
    { id: "deadline-desc", label: "Deadline, latest first" }
  ];
  var DEFAULT_SORT = "posted-desc";
  var DISCIPLINES = [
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
    "Ecology",
    "Entomology",
    "Physiology",
    "Marine biology",
    "Healthcare and clinical",
    "Wet lab",
    "Life sciences"
  ];
  // The visitor's own field and level, kept in their browser only. No account,
  // nothing sent anywhere: picking it once filters the listing pages to it
  // until they change it or choose to see everything.
  var PREF_KEY = "outpost:pref";
  var LEVELS = [
    ["", "Any level"],
    ["phd", "PhD"],
    ["postdoc", "Postdoc"],
    ["job", "Job"],
    ["internship", "Internship"]
  ];

  // Country short forms, so a search for "UK" finds "United Kingdom". Keys are
  // matched against the whole query or against one word of it, already lowered
  // and stripped of punctuation.
  var COUNTRY_ALIASES = {
    "uk": "United Kingdom",
    "gb": "United Kingdom",
    "gbr": "United Kingdom",
    "britain": "United Kingdom",
    "great britain": "United Kingdom",
    "england": "United Kingdom",
    "scotland": "United Kingdom",
    "wales": "United Kingdom",
    "northern ireland": "United Kingdom",
    "us": "United States",
    "usa": "United States",
    "america": "United States",
    "united states of america": "United States",
    "uae": "United Arab Emirates",
    "holland": "Netherlands"
  };
  // Regions that are no country on any listing: "EU" or "Europe" finds every
  // European country the board carries.
  var EUROPE = ["United Kingdom", "Ireland", "Finland", "Italy", "Germany", "France",
    "Spain", "Norway", "Denmark", "Sweden", "Croatia", "Netherlands", "Belgium",
    "Austria", "Switzerland", "Portugal", "Poland", "Czechia", "Iceland"];
  var REGIONS = { "eu": EUROPE, "europe": EUROPE, "european union": EUROPE };
  var cache = {};

  function getJSON(path) {
    if (!cache[path]) {
      cache[path] = fetch(path, { cache: "no-cache" }).then(function (r) {
        if (!r.ok) throw new Error("load failed");
        return r.json();
      }).then(function (d) { return d.items || []; });
    }
    return cache[path];
  }

  function daysTo(dateStr) {
    if (!dateStr) return null;
    var d = new Date(dateStr + "T23:59:59");
    if (isNaN(d)) return null;
    return Math.ceil((d - new Date()) / 86400000);
  }

  function statusOf(item) {
    if (item.status === "closed" || item.status === "expired") return { key: "closed", label: "Closed" };
    if (item.status === "upcoming") return { key: "upcoming", label: "Upcoming" };
    var d = daysTo(item.deadline);
    if (d === null) return { key: "open", label: "Open" };
    if (d < 0) return { key: "closed", label: "Closed" };
    if (d <= 7) return { key: "closing", label: "Closing soon" };
    return { key: "open", label: "Open" };
  }

  function fmtDate(s) {
    if (!s) return "Not specified";
    var d = new Date(s + "T00:00:00");
    if (isNaN(d)) return s;
    return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
  }

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }

  function row(dl, label, value) {
    if (!value) return;
    dl.appendChild(el("dt", null, label));
    dl.appendChild(el("dd", null, value));
  }

  // The date at the top of a card is the day the role went on OUTPOST, which
  // is when it was added to the board. The employer's own advert date is kept
  // separately and shown in Details, so the two never get mixed up.
  function postedKey(item) { return item.added || item.posted || ""; }

  // One to three discipline tags per listing, primary first. Anything outside
  // the fixed vocabulary, a repeat, or a fourth tag is dropped.
  function disciplinesOf(item) {
    var out = [];
    (item.disciplines || []).forEach(function (d) {
      if (out.length >= 3) return;
      if (DISCIPLINES.indexOf(d) === -1) return;
      if (out.indexOf(d) !== -1) return;
      out.push(d);
    });
    return out;
  }

  function comparator(mode) {
    var byDeadline = mode.indexOf("deadline") === 0;
    var asc = /-asc$/.test(mode);
    return function (a, b) {
      var ka = (byDeadline ? a.deadline : postedKey(a)) || "";
      var kb = (byDeadline ? b.deadline : postedKey(b)) || "";
      if (ka !== kb) {
        if (!ka) return 1;
        if (!kb) return -1;
        return (ka < kb ? -1 : 1) * (asc ? 1 : -1);
      }
      var da = a.deadline || "", db = b.deadline || "";
      if (da === db) return 0;
      if (!da) return 1;
      if (!db) return -1;
      return da < db ? -1 : 1;
    };
  }

  function sorted(items, mode) { return items.slice().sort(comparator(mode)); }

  var sortSeq = 0;
  function makeSort(mode, onChange) {
    var wrap = el("div", "sortwrap");
    var id = "sort-panel-" + (++sortSeq);
    var btn = el("button", "sortbtn");
    btn.type = "button";
    btn.title = "Sort";
    btn.setAttribute("aria-label", "Sort listings");
    btn.setAttribute("aria-expanded", "false");
    btn.setAttribute("aria-controls", id);
    btn.innerHTML = '<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true"><line x1="4" y1="21" x2="4" y2="14"></line><line x1="4" y1="10" x2="4" y2="3"></line><line x1="12" y1="21" x2="12" y2="12"></line><line x1="12" y1="8" x2="12" y2="3"></line><line x1="20" y1="21" x2="20" y2="16"></line><line x1="20" y1="12" x2="20" y2="3"></line><line x1="1" y1="14" x2="7" y2="14"></line><line x1="9" y1="8" x2="15" y2="8"></line><line x1="17" y1="16" x2="23" y2="16"></line></svg>';

    var panel = el("div", "sortpanel");
    panel.id = id;
    panel.hidden = true;
    var sel = el("select");
    sel.id = id + "-select";
    SORTS.forEach(function (s) {
      var o = el("option", null, s.label);
      o.value = s.id;
      sel.appendChild(o);
    });
    sel.value = mode;
    var lab = el("label", null, "Sort by");
    lab.htmlFor = sel.id;
    panel.appendChild(lab);
    panel.appendChild(sel);

    function close() {
      btn.setAttribute("aria-expanded", "false");
      panel.hidden = true;
    }

    btn.addEventListener("click", function (e) {
      e.stopPropagation();
      var open = btn.getAttribute("aria-expanded") === "true";
      if (open) { close(); return; }
      btn.setAttribute("aria-expanded", "true");
      panel.hidden = false;
      sel.focus();
    });
    sel.addEventListener("change", function () { onChange(sel.value); });
    panel.addEventListener("click", function (e) { e.stopPropagation(); });
    document.addEventListener("click", function () { if (!panel.hidden) close(); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") close(); });

    wrap.appendChild(btn);
    wrap.appendChild(panel);
    return wrap;
  }

  // A badge, with "PhD" kept in its own case inside an otherwise uppercase label.
  function badge(label, cls) {
    var b = el("span", "badge" + (cls ? " " + cls : ""));
    String(label).split(/(PhD)/).forEach(function (part) {
      if (!part) return;
      if (part === "PhD") b.appendChild(el("span", "keepcase", part));
      else b.appendChild(document.createTextNode(part));
    });
    return b;
  }

  function renderItem(item, archived) {
    var art = el("article", "item");
    if (postedKey(item)) art.appendChild(el("div", "posted", "Posted " + fmtDate(postedKey(item))));
    var link = item.application_url || item.source_url || "";
    var h3 = el("h3");
    if (link) {
      var a = el("a", null, item.title);
      a.href = link;
      a.rel = "noopener";
      h3.appendChild(a);
    } else {
      h3.textContent = item.title;
    }
    art.appendChild(h3);

    if (item.organisation) art.appendChild(el("div", "org", item.organisation));
    var bits = [item.city, item.country].filter(Boolean).join(", ");
    var meta = [bits, item.department].filter(Boolean).join(" · ");
    if (meta) art.appendChild(el("div", "meta", meta));

    // Four badges at most: field, status, type, sector. Research areas and the
    // rest of the discipline tags stay in Details.
    function useful(v) { return v && v !== "Not specified"; }
    var badges = el("div", "badges");
    var st = archived ? { key: "closed", label: "Closed" } : statusOf(item);
    var tags = disciplinesOf(item);
    if (tags.length) badges.appendChild(badge(tags[0], "field"));
    badges.appendChild(badge(st.label, st.key));
    if (useful(item.type)) badges.appendChild(badge(item.type));
    if (useful(item.sector)) badges.appendChild(badge(item.sector));
    art.appendChild(badges);

    art.appendChild(el("div", "deadline", "Deadline: " + fmtDate(item.deadline)));

    var det = el("details", "details");
    det.appendChild(el("summary", null, "Details"));
    var list = el("dl");
    row(list, "Qualification", item.qualification);
    row(list, "Experience", item.experience);
    row(list, "Research area", (item.research_areas || []).join(", "));
    row(list, "Salary / funding", item.salary || item.funding);
    row(list, "Visa", item.visa);
    var advertDate = item.posted && item.posted !== postedKey(item) ? fmtDate(item.posted) : "";
    row(list, "Advert posted", advertDate);
    if (item.contact) {
      list.appendChild(el("dt", null, "Email to apply"));
      var dd = el("dd");
      var mail = el("a", null, item.contact);
      mail.href = "mailto:" + item.contact;
      dd.appendChild(mail);
      if (item.contact_name) dd.appendChild(document.createTextNode(" \u00b7 " + item.contact_name));
      list.appendChild(dd);
    }
    if (item.apply_url && item.apply_url !== (item.application_url || "")) {
      list.appendChild(el("dt", null, "Apply at"));
      var app = el("dd");
      var appLink = el("a", null, "Application portal");
      appLink.href = item.apply_url;
      appLink.rel = "noopener";
      app.appendChild(appLink);
      list.appendChild(app);
    }
    det.appendChild(list);
    if (item.employer_url && item.employer_url !== item.application_url) {
      var p = el("p");
      var ea = el("a", null, "Organisation's page");
      ea.href = item.employer_url; ea.rel = "noopener";
      p.appendChild(ea);
      det.appendChild(p);
    }
    art.appendChild(det);
    // One obvious way in at the foot of the card, to the same place as the title.
    if (link) {
      var viewrole = el("a", "viewrole");
      viewrole.href = link;
      viewrole.rel = "noopener";
      viewrole.setAttribute("aria-label", "View role: " + (item.title || ""));
      viewrole.appendChild(document.createTextNode("View role "));
      var arrow = el("span", "arrow", "\u2192");
      arrow.setAttribute("aria-hidden", "true");
      viewrole.appendChild(arrow);
      art.appendChild(viewrole);
    }
    return art;
  }

  function norm(s) {
    // Lowercase, strip accents so "umea" finds "Umeå" and "zurich" finds
    // "Zürich", drop dots and apostrophes, turn dashes and slashes into
    // spaces, and drop zero-width characters a phone keyboard can leave behind.
    return String(s || "").toLowerCase()
      .normalize("NFD").replace(/[\u0300-\u036f]/g, "")
      .replace(/[\u200b-\u200d\ufeff]/g, "")
      .replace(/[.\u2019']/g, "")
      .replace(/[-_\/]+/g, " ");
  }

  // Everything the card and its Details show: title, who and where it is, and
  // the type, sector, experience and qualification labels, so a search for
  // "phd" finds a listing badged "PhD position" and "academic" finds one
  // badged "Academic / university". Matching is case-insensitive, word by
  // word: a word matches when it starts with what was typed, so "bioinfo"
  // finds "bioinformatics" but "uk" no longer finds "mmu.ac.uk".
  function words(s) {
    return norm(s).split(/[^a-z0-9]+/).filter(Boolean);
  }

  function matches(item, q) {
    if (!q) return true;
    var query = norm(q).replace(/\s+/g, " ").trim();
    if (!query) return true;
    var country = String(item.country || "").trim();
    if (COUNTRY_ALIASES[query]) return country === COUNTRY_ALIASES[query];
    if (REGIONS[query]) return REGIONS[query].indexOf(country) !== -1;

    var hay = words([item.title, item.organisation, item.department, item.city, item.country,
      item.type, item.sector, item.experience, item.qualification,
      (item.research_areas || []).join(" "), disciplinesOf(item).join(" "), item.notes].join(" "));

    return query.split(" ").every(function (w) {
      if (COUNTRY_ALIASES[w]) return country === COUNTRY_ALIASES[w];
      if (REGIONS[w]) return REGIONS[w].indexOf(country) !== -1;
      for (var i = 0; i < hay.length; i++) {
        if (hay[i].indexOf(w) === 0) return true;
      }
      // A plain plural finds its singular: "postdocs" finds "postdoctoral".
      if (w.length > 3 && w.charAt(w.length - 1) === "s") {
        var stem = w.slice(0, -1);
        for (var j = 0; j < hay.length; j++) {
          if (hay[j].indexOf(stem) === 0) return true;
        }
      }
      return false;
    });
  }

  function fillSelect(sel, values, allLabel) {
    var seen = {};
    values.forEach(function (v) {
      if (!v) return;
      var s = String(v).trim();
      if (s) seen[s] = 1;
    });
    sel.innerHTML = "";
    var optAll = el("option", null, allLabel);
    optAll.value = "";
    sel.appendChild(optAll);
    Object.keys(seen).sort().forEach(function (v) {
      var o = el("option", null, v);
      o.value = v;
      sel.appendChild(o);
    });
  }

  function countryOf(item) {
    return String(item.country || "").trim();
  }

  function fillCountries(select, items) {
    var counts = new Map();
    items.forEach(function (item) {
      var country = countryOf(item);
      if (country) counts.set(country, (counts.get(country) || 0) + 1);
    });
    select.replaceChildren(new Option("All countries", ""));
    Array.from(counts.keys()).sort(function (a, b) { return a.localeCompare(b, "en"); }).forEach(function (country) {
      select.add(new Option(country + " (" + counts.get(country) + ")", country));
    });
    select.disabled = !counts.size;
  }

  function loadPref() {
    try {
      var raw = window.localStorage.getItem(PREF_KEY);
      if (!raw) return null;
      var p = JSON.parse(raw);
      if (!p) return null;
      // Older visits saved one field as "field"; read that as a one-item list.
      var fields = Array.isArray(p.fields) ? p.fields : (p.field ? [p.field] : []);
      fields = fields.filter(function (f, i) {
        return DISCIPLINES.indexOf(f) !== -1 && fields.indexOf(f) === i;
      }).slice(0, 4);
      if (!fields.length) return null;
      return { fields: fields, level: String(p.level || "") };
    } catch (e) {
      return null;
    }
  }

  function storePref(pref) {
    try {
      if (pref) window.localStorage.setItem(PREF_KEY, JSON.stringify(pref));
      else window.localStorage.removeItem(PREF_KEY);
    } catch (e) {}
  }

  function levelOf(item) {
    var t = String(item.type || "").toLowerCase();
    if (t.indexOf("phd") !== -1) return "phd";
    if (t.indexOf("postdoc") !== -1) return "postdoc";
    if (t.indexOf("intern") !== -1) return "internship";
    return "job";
  }

  function levelLabel(key) {
    for (var i = 0; i < LEVELS.length; i++) {
      if (LEVELS[i][0] === key) return LEVELS[i][1];
    }
    return "";
  }

  function pageListing(opts) {
    var listEl = document.getElementById("list");
    var countEl = document.getElementById("count");
    var qEl = document.getElementById("q");
    var mode = DEFAULT_SORT;
    var sel = {
      country: document.getElementById("f-country"),
      type: document.getElementById("f-type"),
      sector: document.getElementById("f-sector"),
      experience: document.getElementById("f-experience"),
      qualification: document.getElementById("f-qualification"),
      area: document.getElementById("f-area")
    };
    getJSON(FILES[opts.dataset.dataset]).then(function (items) {
      var params = new URLSearchParams(location.search);
      if (params.get("q") && qEl) qEl.value = params.get("q");
      if (sel.country) fillCountries(sel.country, items);
      if (sel.type) fillSelect(sel.type, items.map(function (i) { return i.type; }), "All types");
      if (sel.sector) fillSelect(sel.sector, items.map(function (i) { return i.sector; }), "All sectors");
      if (sel.experience) fillSelect(sel.experience, items.map(function (i) { return i.experience; }), "All experience levels");
      if (sel.qualification) fillSelect(sel.qualification, items.map(function (i) { return i.qualification; }), "All qualifications");
      if (sel.area) {
        var areas = [];
        items.forEach(function (i) { (i.research_areas || []).forEach(function (a) { areas.push(a); }); });
        fillSelect(sel.area, areas, "All research areas");
      }
      if (sel.country && params.get("country")) {
        sel.country.value = params.get("country");
        if (sel.country.selectedIndex < 0) sel.country.value = "";
      }

      var line = document.querySelector(".resultline");
      if (line && !line.querySelector(".sortwrap")) {
        line.appendChild(makeSort(mode, function (m) { mode = m; draw(); }));
      }

      var pref = loadPref();
      var showEverything = false;
      try {
        showEverything = window.sessionStorage.getItem(PREF_KEY + ":all") === "1";
      } catch (e) {}
      var levelApplies = !!(pref && pref.level) && items.some(function (i) {
        return levelOf(i) === pref.level;
      });
      var lastShown = items.length;

      function prefKeeps(item) {
        if (!pref || showEverything) return true;
        var tags = disciplinesOf(item);
        var hit = pref.fields.some(function (f) { return tags.indexOf(f) !== -1; });
        if (!hit) return false;
        if (pref.level && levelApplies && levelOf(item) !== pref.level) return false;
        return true;
      }

      function prefLabel() {
        return pref.fields.join(", ");
      }

      function setPref(next) {
        pref = next;
        storePref(next);
        showEverything = false;
        try { window.sessionStorage.removeItem(PREF_KEY + ":all"); } catch (e) {}
        draw();
      }

      function setShowEverything(on) {
        showEverything = on;
        try {
          if (on) window.sessionStorage.setItem(PREF_KEY + ":all", "1");
          else window.sessionStorage.removeItem(PREF_KEY + ":all");
        } catch (e) {}
        draw();
      }

      var bar = null;
      function prefBar() {
        if (bar && document.body.contains(bar)) return bar;
        var h1 = document.querySelector(".pageh1");
        if (!h1 || !h1.parentNode) return null;
        bar = el("div", "prefbar");
        bar.id = "prefbar";
        h1.parentNode.insertBefore(bar, h1.nextSibling);
        return bar;
      }

      function checkboxGrid(chosen, onChange) {
        var grid = el("div", "prefgrid");
        var boxes = [];
        DISCIPLINES.forEach(function (d) {
          var lab = el("label", "prefbox");
          var cb = document.createElement("input");
          cb.type = "checkbox";
          cb.value = d;
          cb.checked = chosen.indexOf(d) !== -1;
          cb.addEventListener("change", function () {
            var at = chosen.indexOf(d);
            if (cb.checked) {
              if (at === -1) {
                if (chosen.length >= 4) { cb.checked = false; return; }
                chosen.push(d);
              }
            } else if (at !== -1) {
              chosen.splice(at, 1);
            }
            onChange();
          });
          lab.appendChild(cb);
          lab.appendChild(el("span", null, d));
          grid.appendChild(lab);
          boxes.push({ box: cb, label: lab });
        });
        function sync() {
          var full = chosen.length >= 4;
          boxes.forEach(function (b) {
            b.box.disabled = full && !b.box.checked;
            b.label.className = b.box.disabled ? "prefbox off" : "prefbox";
          });
        }
        return { grid: grid, sync: sync };
      }

      function picker(host, fields, level, onSave, onCancel) {
        var chosen = fields.slice(0, 4);
        var built = checkboxGrid(chosen, function () { sync(); });
        host.appendChild(built.grid);

        var row = el("div", "prefrow");
        var hint = el("span", "preftext", "");
        row.appendChild(hint);

        var l = el("select", null, null);
        l.setAttribute("aria-label", "Your level");
        LEVELS.forEach(function (pair) {
          var o = el("option", null, pair[1]);
          o.value = pair[0];
          if (pair[0] === level) o.selected = true;
          l.appendChild(o);
        });
        row.appendChild(l);

        var save = el("button", "prefgo", "Save");
        save.type = "button";
        save.addEventListener("click", function () {
          var list = chosen.filter(function (f, i) {
            return f && chosen.indexOf(f) === i;
          }).slice(0, 4);
          if (!list.length) return;
          onSave(list, l.value);
        });
        row.appendChild(save);
        if (onCancel) {
          var cancel = el("button", "preflink", "Cancel");
          cancel.type = "button";
          cancel.addEventListener("click", onCancel);
          row.appendChild(cancel);
        }
        host.appendChild(row);

        function sync() {
          built.sync();
          save.disabled = !chosen.length;
          hint.textContent = chosen.length >= 4 ? "Four is the limit" : "Pick up to four";
        }
        sync();
      }

      function drawBar() {
        var host = prefBar();
        if (!host) return;
        host.innerHTML = "";
        if (!pref) {
          host.appendChild(el("span", "preftext", "Show posts for your field"));
          picker(host, [], "", function (fields, level) {
            setPref({ fields: fields, level: level });
          });
          return;
        }
        var label = prefLabel() + (pref.level ? " \u00b7 " + levelLabel(pref.level) : "");
        if (showEverything) {
          host.appendChild(el("span", "preftext", "Showing every field and level."));
        } else if (pref.level && !levelApplies) {
          host.appendChild(el("span", "preftext", "Showing " + label +
            ". No " + levelLabel(pref.level) + " posts on this page yet."));
        } else {
          host.appendChild(el("span", "preftext", "Showing " + label + " \u00b7 " +
            lastShown + (lastShown === 1 ? " post" : " posts")));
        }
        var change = el("button", "preflink", "Change");
        change.type = "button";
        change.addEventListener("click", function () {
          host.innerHTML = "";
          picker(host, pref.fields, pref.level, function (fields, level) {
            setPref({ fields: fields, level: level });
          }, drawBar);
        });
        host.appendChild(change);
        var all = el("button", "preflink", showEverything ? "Use my fields" : "Show everything");
        all.type = "button";
        all.addEventListener("click", function () { setShowEverything(!showEverything); });
        host.appendChild(all);
      }

      function syncFilters() {
        try {
          var u = new URL(location.href);
          if (qEl) {
            var v = qEl.value.trim();
            if (v) u.searchParams.set("q", v);
            else u.searchParams.delete("q");
          }
          if (sel.country) {
            if (sel.country.value) u.searchParams.set("country", sel.country.value);
            else u.searchParams.delete("country");
          }
          history.replaceState(null, "", u);
        } catch (e) {}
      }

      function draw() {
        var q = qEl ? qEl.value : "";
        var showClosed = opts.dataset.dataset === "archive";
        var shown = items.filter(function (i) {
          // A closed post never sits on an open page, whatever the data says
          // and whether or not today's run has archived it yet.
          if (!showClosed && statusOf(i).key === "closed") return false;
          if (!matches(i, q)) return false;
          if (!prefKeeps(i)) return false;
          for (var k in sel) {
            if (!sel[k] || !sel[k].value) continue;
            if (k === "country") {
              if (countryOf(i).toLowerCase() !== String(sel[k].value).toLowerCase()) return false;
            } else if (String(i[k === "area" ? "research_areas" : k] || "").toLowerCase()
                       .indexOf(String(sel[k].value).toLowerCase()) === -1) {
              return false;
            }
          }
          return true;
        });
        shown = sorted(shown, mode);
        lastShown = shown.length;
        drawBar();
        listEl.innerHTML = "";
        if (!shown.length) {
          // Say what was searched, so a zero is never a mystery.
          var said = [];
          if (q.trim()) said.push("\u201c" + q.trim() + "\u201d");
          if (sel.country && sel.country.value) said.push("in " + sel.country.value);
          listEl.appendChild(el("p", "empty", said.length ? "Nothing matches " + said.join(" ") + "." : "Nothing matches those filters."));
        } else {
          shown.forEach(function (i) { listEl.appendChild(renderItem(i, showClosed)); });
        }
        if (countEl) countEl.textContent = shown.length + (shown.length === 1 ? " listing" : " listings");
      }

      [qEl].concat(Object.keys(sel).map(function (k) { return sel[k]; })).forEach(function (c) {
        if (!c) return;
        function onEdit() {
          draw();
          if (c === qEl || c === sel.country) syncFilters();
        }
        c.addEventListener(c === qEl ? "input" : "change", onEdit);
        // The clear (x) button on a search field fires "search" as well.
        if (c === qEl) c.addEventListener("search", onEdit);
      });
      draw();
    }).catch(function () {
      listEl.innerHTML = "";
      listEl.appendChild(el("p", "empty", "Could not load listings."));
    });
  }

  function initNav() {
    var inner = document.querySelector(".site-inner");
    var nav = inner && inner.querySelector("nav.main");
    if (!inner || !nav) return;

    nav.id = "primary-navigation";
    var current = location.pathname.split("/").pop() || "index.html";
    Array.prototype.forEach.call(nav.querySelectorAll("a"), function (link) {
      // The portfolio backlink is not a section of this site: never mark it current.
      if (link.classList.contains("backlink")) { link.removeAttribute("aria-current"); return; }
      var target = new URL(link.href, location.href).pathname.split("/").pop() || "index.html";
      if (target === current) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    });

    if (inner.querySelector(".nav-toggle")) return;
    var toggle = document.createElement("button");
    toggle.className = "nav-toggle";
    toggle.type = "button";
    toggle.textContent = "Menu";
    toggle.setAttribute("aria-controls", nav.id);
    toggle.setAttribute("aria-expanded", "false");

    function setOpen(open) {
      toggle.setAttribute("aria-expanded", String(open));
      inner.classList.toggle("nav-open", open);
    }

    toggle.addEventListener("click", function () {
      setOpen(toggle.getAttribute("aria-expanded") !== "true");
    });
    document.addEventListener("click", function (e) {
      if (inner.contains(e.target)) return;
      if (inner.classList.contains("nav-open")) setOpen(false);
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") setOpen(false);
    });

    inner.insertBefore(toggle, nav);
  }

  function boot() {
    initNav();
    var page = document.querySelector("[data-dataset]");
    if (page) pageListing(page);
    var yr = document.getElementById("year");
    if (yr) yr.textContent = new Date().getFullYear();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();

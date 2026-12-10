#!/usr/bin/env python3
"""
test_milestone2.py - self-check for ACL2 Milestone 2 (Formula 1 Knowledge Graph)

Put this file next to Create_kg.py, config.txt, queries.txt and the 9 CSV files, then run:

    python test_milestone2.py --static     # no Neo4j needed: files, config, queries.txt format, CSV counts
    python test_milestone2.py --fresh      # WIPES the database, builds it with Create_kg.py, runs every check
    python test_milestone2.py              # builds on top of what is there (MERGE), runs every check
    python test_milestone2.py --no-build   # checks the graph already in Neo4j, without running Create_kg.py

What it checks
  1. Files & format   : required files, config.txt keys, config read by key (with an extra DATABASE line),
                        no hardcoded database name, queries.txt UTF-8 + exact "//N. Query N" format,
                        each query starts with MATCH, exact column names, 9 CSV row counts.
  2. Build            : Create_kg.py exits cleanly and runs in under 30 minutes.
  3. Schema           : exactly the 9 labels and 6 relationship types, with the exact counts
                        (51,113 nodes / 163,510 relationships), correct directions and endpoints,
                        exactly one of each required relationship per fact node, no duplicate relationships.
  4. Properties       : every node's properties compared value-by-value AND type-by-type against the CSVs
                        (ints, floats, strings, Neo4j dates), no \\N or "" stored, no extra/renamed properties.
  5. Relationships    : every relationship compared against the foreign keys in the CSVs.
  6. Re-run           : running Create_kg.py again (from another working directory) creates no duplicates.
  7. Queries          : each query's output compared with an independent pandas computation from the CSVs,
                        plus column names and required sort order.
  8. Hidden-style     : a few extra queries like the private ones the graders mention, cross-checked with pandas.
"""

import argparse
import csv
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
TIME_LIMIT_S = 30 * 60

CSV_ROWS = {
    "drivers.csv": 861, "constructors.csv": 212, "circuits.csv": 77, "seasons.csv": 75,
    "status.csv": 139, "races.csv": 1125, "results.csv": 26759, "qualifying.csv": 10494,
    "pit_stops.csv": 11371,
}
EXPECTED_NODES = {
    "Driver": 861, "Constructor": 212, "Circuit": 77, "Season": 75, "Status": 139,
    "Race": 1125, "Result": 26759, "Qualifying": 10494, "PitStop": 11371,
}
EXPECTED_RELS = {
    "AT_CIRCUIT": 1125, "IN_SEASON": 1125, "FOR_RACE": 26759 + 10494 + 11371,
    "BY_DRIVER": 26759 + 10494 + 11371, "FOR_CONSTRUCTOR": 26759 + 10494, "HAS_STATUS": 26759,
}
TOTAL_NODES, TOTAL_RELS = 51113, 163510

# label -> (csv file, id property, [(property, csv column, type)])
SCHEMA = {
    "Driver": ("drivers.csv", "driverId", [
        ("driverId", "driverId", "int"), ("driverRef", "driverRef", "str"), ("number", "number", "int"),
        ("code", "code", "str"), ("forename", "forename", "str"), ("surname", "surname", "str"),
        ("dob", "dob", "date"), ("nationality", "nationality", "str")]),
    "Constructor": ("constructors.csv", "constructorId", [
        ("constructorId", "constructorId", "int"), ("constructorRef", "constructorRef", "str"),
        ("constructor_name", "name", "str"), ("constructor_nationality", "nationality", "str")]),
    "Circuit": ("circuits.csv", "circuitId", [
        ("circuitId", "circuitId", "int"), ("circuitRef", "circuitRef", "str"),
        ("circuit_name", "name", "str"), ("circuit_loc", "location", "str"),
        ("circuit_country", "country", "str"), ("lat", "lat", "float"), ("lng", "lng", "float"),
        ("alt", "alt", "int")]),
    "Season": ("seasons.csv", "year", [("year", "year", "int")]),
    "Status": ("status.csv", "statusId", [("statusId", "statusId", "int"), ("status", "status", "str")]),
    "Race": ("races.csv", "raceId", [
        ("raceId", "raceId", "int"), ("year", "year", "int"), ("round", "round", "int"),
        ("name", "name", "str"), ("date", "date", "date"), ("time", "time", "str")]),
    "Result": ("results.csv", "resultId", [
        ("resultId", "resultId", "int"), ("number", "number", "int"), ("grid", "grid", "int"),
        ("position", "position", "int"), ("positionText", "positionText", "str"),
        ("positionOrder", "positionOrder", "int"), ("points", "points", "float"), ("laps", "laps", "int"),
        ("time", "time", "str"), ("milliseconds", "milliseconds", "int"), ("fastestLap", "fastestLap", "int"),
        ("rank", "rank", "int"), ("fastestLapTime", "fastestLapTime", "str"),
        ("fastestLapSpeed", "fastestLapSpeed", "float")]),
    "Qualifying": ("qualifying.csv", "qualifyId", [
        ("qualifyId", "qualifyId", "int"), ("number", "number", "int"), ("position", "position", "int"),
        ("q1", "q1", "str"), ("q2", "q2", "str"), ("q3", "q3", "str")]),
    "PitStop": ("pit_stops.csv", "eventId", [
        ("eventId", None, "eventId"), ("stop", "stop", "int"), ("lap", "lap", "int"), ("time", "time", "str"),
        ("duration", "duration", "str"), ("milliseconds", "milliseconds", "int")]),
}

# (source label, relationship, target label, target id property, csv column on the source's csv)
RELS = [
    ("Race", "AT_CIRCUIT", "Circuit", "circuitId", "circuitId"),
    ("Race", "IN_SEASON", "Season", "year", "year"),
    ("Result", "FOR_RACE", "Race", "raceId", "raceId"),
    ("Result", "BY_DRIVER", "Driver", "driverId", "driverId"),
    ("Result", "FOR_CONSTRUCTOR", "Constructor", "constructorId", "constructorId"),
    ("Result", "HAS_STATUS", "Status", "statusId", "statusId"),
    ("Qualifying", "FOR_RACE", "Race", "raceId", "raceId"),
    ("Qualifying", "BY_DRIVER", "Driver", "driverId", "driverId"),
    ("Qualifying", "FOR_CONSTRUCTOR", "Constructor", "constructorId", "constructorId"),
    ("PitStop", "FOR_RACE", "Race", "raceId", "raceId"),
    ("PitStop", "BY_DRIVER", "Driver", "driverId", "driverId"),
]

QUERY_COLUMNS = {
    1: ["Driver", "Points", "Wins"],
    2: ["Constructor", "Entries", "Classified", "Reliability"],
    3: ["Constructor", "Shared_Races", "Hamilton_Ahead", "Bottas_Ahead"],
    4: ["Driver", "Starts", "Avg_Finish", "Wins"],
    5: ["Drivers_Changed", "Drivers"],
}
# required sort order: list of (column, descending?)
QUERY_SORT = {
    1: [("Points", True), ("Wins", True)],
    2: [("Reliability", True)],
    4: [("Avg_Finish", False), ("Wins", True)],
}


# ----------------------------------------------------------------------------
# Tiny reporting framework
# ----------------------------------------------------------------------------
class Report:
    def __init__(self):
        self.passed = self.failed = self.warned = 0
        self.failures = []

    def section(self, title):
        print(f"\n=== {title} ===")

    def check(self, name, ok, detail=""):
        if ok:
            self.passed += 1
            print(f"  PASS  {name}")
        else:
            self.failed += 1
            self.failures.append(name)
            print(f"  FAIL  {name}" + (f"\n        -> {detail}" if detail else ""))
        return ok

    def warn(self, name, detail=""):
        self.warned += 1
        print(f"  WARN  {name}" + (f"\n        -> {detail}" if detail else ""))

    def summary(self):
        print("\n" + "=" * 60)
        print(f"{self.passed} passed, {self.failed} failed, {self.warned} warnings")
        if self.failures:
            print("Failed checks:")
            for f in self.failures:
                print(f"  - {f}")
        else:
            print("All checks passed.")
        return self.failed == 0


R = Report()


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------
def read_csv(name):
    with open(os.path.join(HERE, name), newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def conv(v, t):
    """Independent re-implementation of the spec's typing rules (None = must be omitted)."""
    if v is None:
        return None
    v = v.strip()
    if v in ("", "\\N"):
        return None
    if t == "int":
        try:
            return int(v)
        except ValueError:
            return int(float(v))
    if t == "float":
        return float(v)
    if t == "date":
        return date.fromisoformat(v)
    return v


PY_TYPE = {"int": int, "float": float, "str": str, "date": date, "eventId": str}


def short(items, n=5):
    items = list(items)
    return f"{items[:n]}{' ...(+%d more)' % (len(items) - n) if len(items) > n else ''}"


def read_config(path):
    cfg = {}
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                cfg[k.strip().upper()] = v.strip()
    return cfg


def parse_queries(text):
    """Split queries.txt the way an autograder would: on '//N. Query N' header lines."""
    headers = list(re.finditer(r"^//(\d+)\. Query (\d+)[ \t]*$", text, flags=re.M))
    out = []
    for i, m in enumerate(headers):
        end = headers[i + 1].start() if i + 1 < len(headers) else len(text)
        out.append((int(m.group(1)), int(m.group(2)), text[m.end():end].strip()))
    return out, headers


# ----------------------------------------------------------------------------
# 1. Static checks (no Neo4j)
# ----------------------------------------------------------------------------
def static_checks():
    R.section("1. Files & format (no Neo4j needed)")

    for f in ["Create_kg.py", "config.txt", "queries.txt"]:
        R.check(f"{f} exists", os.path.isfile(os.path.join(HERE, f)))

    # config.txt
    cfg_path = os.path.join(HERE, "config.txt")
    if os.path.isfile(cfg_path):
        raw = open(cfg_path, encoding="utf-8-sig").read()
        cfg = read_config(cfg_path)
        for key in ("URI", "USERNAME", "PASSWORD"):
            R.check(f"config.txt has {key}=", re.search(rf"^{key}=", raw, flags=re.M) is not None)
        if cfg.get("PASSWORD") == "your_password":
            R.warn("config.txt still has PASSWORD=your_password",
                   "fine for submission if the TA said to, but your local runs need the real password")

    # Create_kg.py: no hardcoded database, reads config by key
    script = os.path.join(HERE, "Create_kg.py")
    if os.path.isfile(script):
        src = open(script, encoding="utf-8").read()
        R.check("Create_kg.py has no hardcoded database name",
                re.search(r"database\s*=\s*['\"]", src) is None and
                re.search(r"\bUSE\s+\w+", src) is None)
        R.check("Create_kg.py references config.txt", "config.txt" in src)
        R.check("Create_kg.py uses the official neo4j Python driver", "from neo4j import" in src or "import neo4j" in src)
        try:
            sys.path.insert(0, HERE)
            import importlib
            mod = importlib.import_module("Create_kg")
            if hasattr(mod, "read_config"):
                with tempfile.TemporaryDirectory() as d:
                    p = os.path.join(d, "config.txt")
                    with open(p, "w", encoding="utf-8") as f:   # shuffled order + DATABASE line
                        f.write("DATABASE=graderdb\nPASSWORD=p@ss=word\nURI=neo4j://example:7687\nUSERNAME=grader\n")
                    c = mod.read_config(p)
                    R.check("config is read by key (shuffled lines + extra DATABASE line)",
                            c.get("URI") == "neo4j://example:7687" and c.get("USERNAME") == "grader"
                            and c.get("PASSWORD") == "p@ss=word", f"got {c}")
            else:
                R.warn("could not find read_config() to test config parsing; check it reads by key")
        except ImportError as e:
            R.warn("could not import Create_kg.py (is the neo4j package installed?)", str(e))

    # queries.txt
    qpath = os.path.join(HERE, "queries.txt")
    if os.path.isfile(qpath):
        data = open(qpath, "rb").read()
        try:
            text = data.decode("utf-8")
            R.check("queries.txt is valid UTF-8", True)
        except UnicodeDecodeError as e:
            R.check("queries.txt is valid UTF-8", False, str(e))
            return
        R.check("queries.txt has no BOM", not data.startswith(b"\xef\xbb\xbf"),
                "save as plain UTF-8 (without BOM)")
        queries, headers = parse_queries(text)
        R.check("queries.txt starts with '//1. Query 1'", text.lstrip().startswith("//1. Query 1"))
        R.check("exactly 5 headers in the form //N. Query N", len(headers) == 5,
                f"found {[h.group(0) for h in headers]}")
        R.check("queries are numbered 1..5 in order",
                [(a, b) for a, b, _ in queries] == [(i, i) for i in range(1, 6)],
                f"found {[(a, b) for a, b, _ in queries]}")
        for n, _, body in queries:
            R.check(f"Q{n} body starts with MATCH", body.startswith("MATCH"), f"starts with: {body[:30]!r}")
            R.check(f"Q{n} contains RETURN", re.search(r"\bRETURN\b", body) is not None)
            R.check(f"Q{n} has no ';' and no '//' comments inside", ";" not in body and "//" not in body)
            last_return = body[body.rfind("RETURN"):]
            aliases = re.findall(r"\bAS\s+([A-Za-z_][A-Za-z0-9_]*)", last_return)
            want = QUERY_COLUMNS.get(n, [])
            R.check(f"Q{n} returns exactly {want}", aliases == want, f"found {aliases}")

    # CSV files
    for name, rows in CSV_ROWS.items():
        p = os.path.join(HERE, name)
        if not os.path.isfile(p):
            R.check(f"{name} present", False, "put the CSV files next to this script")
            continue
        n = len(read_csv(name))
        R.check(f"{name} has {rows:,} rows", n == rows, f"found {n:,}")


# ----------------------------------------------------------------------------
# Neo4j helpers
# ----------------------------------------------------------------------------
def connect():
    from neo4j import GraphDatabase
    cfg = read_config(os.path.join(HERE, "config.txt"))
    drv = GraphDatabase.driver(cfg["URI"], auth=(cfg["USERNAME"], cfg["PASSWORD"]))
    drv.verify_connectivity()
    kw = {"database": cfg["DATABASE"]} if cfg.get("DATABASE") else {}
    return drv, kw


def q(drv, kw, cypher, **params):
    with drv.session(**kw) as s:
        res = s.run(cypher, **params)
        keys = res.keys()
        recs = [r for r in res]
    return list(keys), recs


def counts(drv, kw):
    _, a = q(drv, kw, "MATCH (n) RETURN count(n) AS c")
    _, b = q(drv, kw, "MATCH ()-[r]->() RETURN count(r) AS c")
    return a[0]["c"], b[0]["c"]


def run_build(cwd, label):
    t0 = time.time()
    try:
        p = subprocess.run([sys.executable, os.path.join(HERE, "Create_kg.py")], cwd=cwd,
                           capture_output=True, text=True, timeout=TIME_LIMIT_S)
    except subprocess.TimeoutExpired:
        R.check(f"{label}: Create_kg.py finishes within 30 minutes", False, "timed out")
        return False
    dt = time.time() - t0
    ok = R.check(f"{label}: Create_kg.py exits with code 0", p.returncode == 0,
                 (p.stderr or p.stdout)[-1500:])
    R.check(f"{label}: runs in under 30 minutes ({dt:.1f}s)", dt < TIME_LIMIT_S)
    return ok


# ----------------------------------------------------------------------------
# 3-5. Graph checks
# ----------------------------------------------------------------------------
def schema_checks(drv, kw):
    R.section("3. Schema: labels, relationship types, counts, directions")
    n, r = counts(drv, kw)
    R.check(f"total nodes = {TOTAL_NODES:,}", n == TOTAL_NODES, f"found {n:,}")
    R.check(f"total relationships = {TOTAL_RELS:,}", r == TOTAL_RELS, f"found {r:,}")

    _, recs = q(drv, kw, "MATCH (n) RETURN labels(n) AS ls, count(*) AS c")
    by_labels = {tuple(sorted(x["ls"])): x["c"] for x in recs}
    multi = {k: v for k, v in by_labels.items() if len(k) != 1}
    R.check("every node has exactly one label", not multi, f"{multi}")
    got = {k[0]: v for k, v in by_labels.items() if len(k) == 1}
    R.check("no unexpected labels", set(got) <= set(EXPECTED_NODES), f"extra: {set(got) - set(EXPECTED_NODES)}")
    for lab, c in EXPECTED_NODES.items():
        R.check(f":{lab} count = {c:,}", got.get(lab, 0) == c, f"found {got.get(lab, 0):,}")

    _, recs = q(drv, kw, "MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS c")
    got = {x["t"]: x["c"] for x in recs}
    R.check("no unexpected relationship types", set(got) <= set(EXPECTED_RELS),
            f"extra: {set(got) - set(EXPECTED_RELS)}")
    for t, c in EXPECTED_RELS.items():
        R.check(f":{t} count = {c:,}", got.get(t, 0) == c, f"found {got.get(t, 0):,}")

    allowed = {(s, t, d) for s, t, d, _, _ in RELS}
    _, recs = q(drv, kw, "MATCH (a)-[r]->(b) RETURN labels(a)[0] AS s, type(r) AS t, labels(b)[0] AS d, count(*) AS c")
    wrong = [(x["s"], x["t"], x["d"], x["c"]) for x in recs if (x["s"], x["t"], x["d"]) not in allowed]
    R.check("every relationship has the schema's direction and endpoints", not wrong, short(wrong))

    for s, t, d, _, _ in RELS:
        _, recs = q(drv, kw, f"MATCH (f:{s}) OPTIONAL MATCH (f)-[r:{t}]->(:{d}) "
                             f"WITH f, count(r) AS c WHERE c <> 1 RETURN count(f) AS bad")
        R.check(f"every :{s} has exactly one -[:{t}]->(:{d})", recs[0]["bad"] == 0,
                f"{recs[0]['bad']} nodes with 0 or 2+")

    _, recs = q(drv, kw, "MATCH (a)-[r]->(b) WITH a, b, type(r) AS t, count(*) AS c WHERE c > 1 RETURN count(*) AS dup")
    R.check("no duplicate relationships", recs[0]["dup"] == 0, f"{recs[0]['dup']} duplicated pairs")

    try:
        _, recs = q(drv, kw, "SHOW CONSTRAINTS YIELD labelsOrTypes, properties, type "
                             "RETURN labelsOrTypes, properties, type")
        have = {(x["labelsOrTypes"][0], x["properties"][0]) for x in recs
                if x["labelsOrTypes"] and x["properties"] and "UNIQUE" in x["type"]}
        missing = [(lab, spec[1]) for lab, spec in SCHEMA.items() if (lab, spec[1]) not in have]
        if missing:
            R.warn("uniqueness constraints missing (not required, but protects against duplicates)", short(missing))
        else:
            R.check("uniqueness constraint on every identifier", True)
    except Exception as e:
        R.warn("could not list constraints", str(e)[:200])


def property_checks(drv, kw):
    R.section("4. Properties: every value and type vs. the CSVs, no missing values stored")
    from neo4j.time import Date as NeoDate

    for lab, (fname, idp, props) in SCHEMA.items():
        rows = read_csv(fname)
        expected = {}
        for row in rows:
            e = {}
            for prop, col, t in props:
                if t == "eventId":
                    v = f"{conv(row['raceId'], 'int')}:{conv(row['driverId'], 'int')}:{conv(row['stop'], 'int')}"
                else:
                    v = conv(row.get(col), t)
                if v is not None:
                    e[prop] = (v, t)
            expected[e[idp][0]] = e

        _, recs = q(drv, kw, f"MATCH (n:{lab}) RETURN properties(n) AS p")
        allowed = {p for p, _, _ in props}
        extra, missing_id, dup, bad_type, bad_val, missing_prop, extra_prop, empty = [], 0, 0, [], [], [], [], []
        seen = set()
        for rec in recs:
            p = dict(rec["p"])
            for k, v in p.items():
                if isinstance(v, NeoDate):
                    p[k] = v.to_native()
                if isinstance(v, str) and v.strip() in ("", "\\N"):
                    empty.append((p.get(idp), k))
            extra.extend(k for k in p if k not in allowed)
            if idp not in p:
                missing_id += 1
                continue
            key = p[idp]
            if key in seen:
                dup += 1
            seen.add(key)
            exp = expected.get(key)
            if exp is None:
                continue
            for prop, (ev, t) in exp.items():
                if prop not in p:
                    missing_prop.append((key, prop))
                    continue
                gv = p[prop]
                if type(gv) is not PY_TYPE[t] or isinstance(gv, bool):
                    bad_type.append((key, prop, type(gv).__name__, t))
                elif (t == "float" and not math.isclose(gv, ev, rel_tol=1e-9, abs_tol=1e-9)) or (t != "float" and gv != ev):
                    bad_val.append((key, prop, gv, ev))
            for prop in p:
                if prop in allowed and prop not in exp:
                    extra_prop.append((key, prop, p[prop]))

        R.check(f":{lab} has only schema properties", not extra, f"unexpected: {sorted(set(extra))}")
        R.check(f":{lab} every node has {idp} and it is unique", missing_id == 0 and dup == 0,
                f"{missing_id} without id, {dup} duplicates")
        R.check(f":{lab} identifiers match the CSV exactly", seen == set(expected),
                f"missing {short(set(expected) - seen)}, extra {short(seen - set(expected))}")
        R.check(f":{lab} property types (int/float/str/date)", not bad_type, short(bad_type))
        R.check(f":{lab} property values match the CSV", not bad_val, short(bad_val))
        R.check(f":{lab} no property lost", not missing_prop, short(missing_prop))
        R.check(f":{lab} missing CSV values (\\N / empty) are omitted, not stored",
                not extra_prop and not empty, short(extra_prop + empty))


def relationship_checks(drv, kw):
    R.section("5. Relationships: every link vs. the CSV foreign keys")
    for s, t, d, dprop, col in RELS:
        fname, sid, props = SCHEMA[s]
        expected = {}
        for row in read_csv(fname):
            if s == "PitStop":
                key = f"{conv(row['raceId'], 'int')}:{conv(row['driverId'], 'int')}:{conv(row['stop'], 'int')}"
            else:
                key = conv(row[sid], "int")
            expected[key] = conv(row[col], "int")
        _, recs = q(drv, kw, f"MATCH (a:{s})-[:{t}]->(b:{d}) RETURN a.{sid} AS a, b.{dprop} AS b")
        got = {}
        for x in recs:
            got.setdefault(x["a"], []).append(x["b"])
        wrong = [(k, got.get(k), v) for k, v in expected.items() if got.get(k) != [v]]
        R.check(f"({s})-[:{t}]->({d}) matches {fname}.{col}", not wrong, short(wrong))
        _, recs = q(drv, kw, f"MATCH (r:Race)-[:IN_SEASON]->(s:Season) WHERE r.year <> s.year RETURN count(*) AS c") \
            if t == "IN_SEASON" else (None, None)
        if recs is not None:
            R.check("Race.year equals its Season.year", recs[0]["c"] == 0)


# ----------------------------------------------------------------------------
# 7. Queries vs. independent pandas computation
# ----------------------------------------------------------------------------
def reference_answers():
    import pandas as pd

    def rd(f):
        return pd.read_csv(os.path.join(HERE, f), na_values=["\\N"], keep_default_na=False, encoding="utf-8-sig")

    drivers, cons, races = rd("drivers.csv"), rd("constructors.csv"), rd("races.csv")
    results, status = rd("results.csv"), rd("status.csv")
    dname = dict(zip(drivers.driverId, drivers.forename.astype(str) + " " + drivers.surname.astype(str)))
    cname = dict(zip(cons.constructorId, cons.name))
    r = results.merge(races[["raceId", "year", "circuitId", "date"]], on="raceId") \
               .merge(status, on="statusId")
    r["win"] = (r.position == 1).astype(int)

    ans = {}
    # Q1
    g = r[r.year == 2021].groupby("driverId").agg(Points=("points", "sum"), Wins=("win", "sum"))
    ans[1] = {dname[i]: (float(row.Points), int(row.Wins)) for i, row in g.iterrows()}
    # Q2
    w = r[(r.year >= 2014) & (r.year <= 2021)].copy()
    w["cls"] = ((w.status == "Finished") | w.status.str.startswith("+")).astype(int)
    g = w.groupby("constructorId").agg(Entries=("resultId", "count"), Classified=("cls", "sum"))
    g = g[g.Entries >= 100]
    ans[2] = {cname[i]: (int(row.Entries), int(row.Classified), row.Classified / row.Entries) for i, row in g.iterrows()}
    # Q3
    h = results[results.driverId == 1][["raceId", "constructorId", "positionOrder"]]
    b = results[results.driverId == 822][["raceId", "constructorId", "positionOrder"]]
    m = h.merge(b, on=["raceId", "constructorId"], suffixes=("_h", "_b"))
    ans[3] = {}
    for cid, grp in m.groupby("constructorId"):
        ans[3][cname[cid]] = (int(grp.raceId.nunique()),
                              int((grp.positionOrder_h < grp.positionOrder_b).sum()),
                              int((grp.positionOrder_b < grp.positionOrder_h).sum()))
    # Q4
    w = r[(r.circuitId == 6) & (r.date < "2020-01-01") &
          (~r.status.isin(["Did not qualify", "Did not prequalify", "Withdrew"]))]
    g = w.groupby("driverId").agg(Starts=("raceId", "nunique"), Avg=("positionOrder", "mean"), Wins=("win", "sum"))
    g = g[g.Starts >= 5]
    ans[4] = {dname[i]: (int(row.Starts), float(row.Avg), int(row.Wins)) for i, row in g.iterrows()}
    # Q5
    w = r[r.year.isin([2020, 2021])].groupby(["driverId", "year", "constructorId"]).size().reset_index(name="n")
    w = w.sort_values(["driverId", "year", "n", "constructorId"], ascending=[True, True, False, True])
    prim = w.drop_duplicates(["driverId", "year"]).pivot(index="driverId", columns="year", values="constructorId")
    prim = prim.dropna()
    changed = prim[prim[2020] != prim[2021]].index
    ans[5] = sorted(dname[i] for i in changed)
    return ans


def is_sorted(rows, keys):
    for a, b in zip(rows, rows[1:]):
        for col, desc in keys:
            x, y = a[col], b[col]
            if x == y or (isinstance(x, float) and math.isclose(x, y, abs_tol=1e-9)):
                continue
            if (x < y) == desc:
                return False
            break
    return True


def close(a, b, tol=0.005):
    return math.isclose(float(a), float(b), abs_tol=tol)


def query_checks(drv, kw):
    R.section("7. Verification queries vs. an independent pandas computation")
    try:
        ref = reference_answers()
    except ImportError:
        R.warn("pandas not installed: skipping answer comparison (pip install pandas)")
        ref = None
    text = open(os.path.join(HERE, "queries.txt"), encoding="utf-8").read()
    queries, _ = parse_queries(text)
    for n, _, body in queries:
        t0 = time.time()
        try:
            cols, recs = q(drv, kw, body)
        except Exception as e:
            R.check(f"Q{n} runs without error", False, str(e)[:300])
            continue
        rows = [dict(x) for x in recs]
        R.check(f"Q{n} runs ({time.time() - t0:.2f}s, {len(rows)} rows)", True)
        R.check(f"Q{n} column names are exactly {QUERY_COLUMNS[n]}", cols == QUERY_COLUMNS[n], f"got {cols}")
        if cols != QUERY_COLUMNS[n]:
            continue
        if n in QUERY_SORT:
            R.check(f"Q{n} sorted by {QUERY_SORT[n]}", is_sorted(rows, QUERY_SORT[n]))
        if ref is None:
            continue
        exp = ref[n]
        if n == 1:
            got = {x["Driver"]: (x["Points"], x["Wins"]) for x in rows}
            bad = [k for k in exp if k not in got or not close(got[k][0], exp[k][0]) or got[k][1] != exp[k][1]]
            ok = len(rows) == len(exp) and not bad
        elif n == 2:
            got = {x["Constructor"]: (x["Entries"], x["Classified"], x["Reliability"]) for x in rows}
            bad = [k for k in exp if k not in got or got[k][:2] != exp[k][:2] or not close(got[k][2], exp[k][2])
                   or not (0 <= got[k][2] <= 1)]
            ok = len(rows) == len(exp) and not bad
        elif n == 3:
            got = {x["Constructor"]: (x["Shared_Races"], x["Hamilton_Ahead"], x["Bottas_Ahead"]) for x in rows}
            bad = [k for k in exp if got.get(k) != exp[k]]
            ok = len(rows) == len(exp) and not bad
        elif n == 4:
            got = {x["Driver"]: (x["Starts"], x["Avg_Finish"], x["Wins"]) for x in rows}
            bad = [k for k in exp if k not in got or got[k][0] != exp[k][0] or not close(got[k][1], exp[k][1])
                   or got[k][2] != exp[k][2]]
            ok = len(rows) == len(exp) and not bad
        else:
            ok = len(rows) == 1 and rows[0]["Drivers_Changed"] == len(exp) and sorted(rows[0]["Drivers"]) == exp
            bad = [] if ok else [f"got {rows[:1]}, expected {len(exp)}: {exp}"]
        R.check(f"Q{n} answer matches pandas ({len(exp) if n != 5 else len(exp)} expected)", ok,
                f"rows={len(rows)} expected={len(exp)}; mismatched: {short(bad)}")
        if n == 5 and rows:
            print(f"        Q5 -> {rows[0]['Drivers_Changed']} drivers changed")


# ----------------------------------------------------------------------------
# 8. Hidden-style probe queries
# ----------------------------------------------------------------------------
def probe_checks(drv, kw):
    R.section("8. Extra 'private-style' queries vs. the CSVs")
    quali = read_csv("qualifying.csv")
    pits = read_csv("pit_stops.csv")
    races = {conv(r["raceId"], "int"): r for r in read_csv("races.csv")}
    circuits = {conv(c["circuitId"], "int"): c for c in read_csv("circuits.csv")}

    poles = sum(1 for x in quali if x["driverId"] == "1" and conv(x["position"], "int") == 1)
    _, rec = q(drv, kw, "MATCH (q:Qualifying {position: 1})-[:BY_DRIVER]->(:Driver {driverId: 1}) RETURN count(q) AS c")
    R.check(f"Hamilton qualifying P1 count = {poles}", rec[0]["c"] == poles, f"got {rec[0]['c']}")

    no_q3 = sum(1 for x in quali if conv(x.get("q3"), "str") is None)
    _, rec = q(drv, kw, "MATCH (q:Qualifying) WHERE q.q3 IS NULL RETURN count(q) AS c")
    R.check(f"Qualifying without q3 = {no_q3}", rec[0]["c"] == no_q3, f"got {rec[0]['c']}")

    race_id = conv(pits[0]["raceId"], "int")
    stops = [x for x in pits if conv(x["raceId"], "int") == race_id]
    ms = sum(conv(x["milliseconds"], "int") for x in stops)
    _, rec = q(drv, kw, "MATCH (p:PitStop)-[:FOR_RACE]->(:Race {raceId: $id}) "
                        "RETURN count(p) AS c, sum(p.milliseconds) AS ms", id=race_id)
    R.check(f"pit stops in race {race_id}: {len(stops)} totalling {ms} ms",
            rec[0]["c"] == len(stops) and rec[0]["ms"] == ms, f"got {dict(rec[0])}")

    italy = sum(1 for r in races.values() if circuits[conv(r["circuitId"], "int")]["country"] == "Italy")
    _, rec = q(drv, kw, "MATCH (r:Race)-[:AT_CIRCUIT]->(:Circuit {circuit_country: 'Italy'}) RETURN count(r) AS c")
    R.check(f"races held in Italy = {italy}", rec[0]["c"] == italy, f"got {rec[0]['c']}")

    _, rec = q(drv, kw, "MATCH (r:Race) WHERE r.date >= date('2021-01-01') AND r.date < date('2022-01-01') "
                        "RETURN count(r) AS c")
    exp = sum(1 for r in races.values() if r["date"].startswith("2021"))
    R.check(f"date filtering works on Race.date (2021 races = {exp})", rec[0]["c"] == exp, f"got {rec[0]['c']}")

    _, rec = q(drv, kw, "MATCH (d:Driver {driverId: 1}) RETURN d.dob.year AS y")
    R.check("Driver.dob is a real date (d.dob.year works)", rec and rec[0]["y"] == 1985, f"got {rec}")


# ----------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--static", action="store_true", help="only checks that need no Neo4j")
    ap.add_argument("--fresh", action="store_true", help="wipe the database before building (DELETES ALL DATA in it)")
    ap.add_argument("--no-build", action="store_true", help="do not run Create_kg.py, test the existing graph")
    args = ap.parse_args()

    static_checks()
    if args.static:
        sys.exit(0 if R.summary() else 1)

    try:
        drv, kw = connect()
    except Exception as e:
        R.check("connect to Neo4j with config.txt", False, str(e)[:300])
        sys.exit(0 if R.summary() else 1)

    try:
        if not args.no_build:
            R.section("2. Build")
            if args.fresh:
                with drv.session(**kw) as s:
                    while s.run("MATCH (n) WITH n LIMIT 10000 DETACH DELETE n RETURN count(*) AS c").single()["c"]:
                        pass
                print("  (database wiped)")
            run_build(HERE, "first run")

        schema_checks(drv, kw)
        property_checks(drv, kw)
        relationship_checks(drv, kw)

        if not args.no_build:
            R.section("6. Re-run: no duplicates (run from a different working directory)")
            before = counts(drv, kw)
            other = tempfile.mkdtemp()
            try:
                run_build(other, "second run")
            finally:
                shutil.rmtree(other, ignore_errors=True)
            after = counts(drv, kw)
            R.check("node/relationship counts unchanged after re-run", before == after, f"{before} -> {after}")

        query_checks(drv, kw)
        probe_checks(drv, kw)
    finally:
        drv.close()

    sys.exit(0 if R.summary() else 1)


if __name__ == "__main__":
    main()

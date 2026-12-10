"""
Create_kg.py - ACL2 Milestone 2: Formula 1 Knowledge Graph

Builds the Formula 1 Knowledge Graph in Neo4j from the CSV files located in the
same directory as this script, following the exact schema in the milestone description.

* Credentials are read from config.txt BY KEY (URI, USERNAME, PASSWORD).
  If config.txt also has a DATABASE line, that database is used; otherwise the
  server's default database is used (no database name is hardcoded).
* Parent nodes (Driver, Constructor, Circuit, Season, Status, Race) are created
  before the fact nodes (Result, Qualifying, PitStop) that link to them.
* Every node and relationship is created with MERGE on a unique key, backed by
  uniqueness constraints, so re-running the script creates no duplicates.
* Missing values (\\N or empty cells) are never stored: the property is omitted.
"""

import csv
import os
import time
from datetime import date

from neo4j import GraphDatabase

try:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
except NameError:  # running inside a notebook
    BASE_DIR = os.getcwd()

BATCH_SIZE = 5000
MISSING = {"", "\\N"}


# ----------------------------------------------------------------------------
# Config
# ----------------------------------------------------------------------------
def read_config(path=None):
    """Read KEY=VALUE pairs from config.txt by key (line order does not matter)."""
    path = path or os.path.join(BASE_DIR, "config.txt")
    cfg = {}
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            cfg[key.strip().upper()] = value.strip()
    for key in ("URI", "USERNAME", "PASSWORD"):
        if not cfg.get(key):
            raise ValueError(f"config.txt is missing the {key} entry")
    return cfg


# ----------------------------------------------------------------------------
# Value parsing (missing values -> None -> property omitted)
# ----------------------------------------------------------------------------
def _clean(v):
    if v is None:
        return None
    v = v.strip()
    return None if v in MISSING else v


def as_str(v):
    return _clean(v)


def as_int(v):
    v = _clean(v)
    if v is None:
        return None
    try:
        return int(v)
    except ValueError:
        return int(float(v))


def as_float(v):
    v = _clean(v)
    return None if v is None else float(v)


def as_date(v):
    v = _clean(v)
    return None if v is None else date.fromisoformat(v)


def compact(d):
    """Drop keys whose value is missing, so no null/\\N property is ever stored."""
    return {k: v for k, v in d.items() if v is not None}


def read_csv(name):
    with open(os.path.join(BASE_DIR, name), newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


# ----------------------------------------------------------------------------
# Row builders (CSV -> typed property maps)
# ----------------------------------------------------------------------------
def driver_rows():
    return [compact({
        "driverId": as_int(r["driverId"]),
        "driverRef": as_str(r["driverRef"]),
        "number": as_int(r["number"]),
        "code": as_str(r["code"]),
        "forename": as_str(r["forename"]),
        "surname": as_str(r["surname"]),
        "dob": as_date(r["dob"]),
        "nationality": as_str(r["nationality"]),
    }) for r in read_csv("drivers.csv")]


def constructor_rows():
    return [compact({
        "constructorId": as_int(r["constructorId"]),
        "constructorRef": as_str(r["constructorRef"]),
        "constructor_name": as_str(r["name"]),
        "constructor_nationality": as_str(r["nationality"]),
    }) for r in read_csv("constructors.csv")]


def circuit_rows():
    return [compact({
        "circuitId": as_int(r["circuitId"]),
        "circuitRef": as_str(r["circuitRef"]),
        "circuit_name": as_str(r["name"]),
        "circuit_loc": as_str(r["location"]),
        "circuit_country": as_str(r["country"]),
        "lat": as_float(r["lat"]),
        "lng": as_float(r["lng"]),
        "alt": as_int(r["alt"]),
    }) for r in read_csv("circuits.csv")]


def season_rows():
    return [{"year": as_int(r["year"])} for r in read_csv("seasons.csv")]


def status_rows():
    return [compact({
        "statusId": as_int(r["statusId"]),
        "status": as_str(r["status"]),
    }) for r in read_csv("status.csv")]


def race_rows():
    return [{
        "props": compact({
            "raceId": as_int(r["raceId"]),
            "year": as_int(r["year"]),
            "round": as_int(r["round"]),
            "name": as_str(r["name"]),
            "date": as_date(r["date"]),
            "time": as_str(r["time"]),
        }),
        "circuitId": as_int(r["circuitId"]),
        "year": as_int(r["year"]),
    } for r in read_csv("races.csv")]


def result_rows():
    return [{
        "props": compact({
            "resultId": as_int(r["resultId"]),
            "number": as_int(r["number"]),
            "grid": as_int(r["grid"]),
            "position": as_int(r["position"]),
            "positionText": as_str(r["positionText"]),
            "positionOrder": as_int(r["positionOrder"]),
            "points": as_float(r["points"]),
            "laps": as_int(r["laps"]),
            "time": as_str(r["time"]),
            "milliseconds": as_int(r["milliseconds"]),
            "fastestLap": as_int(r["fastestLap"]),
            "rank": as_int(r["rank"]),
            "fastestLapTime": as_str(r["fastestLapTime"]),
            "fastestLapSpeed": as_float(r["fastestLapSpeed"]),
        }),
        "raceId": as_int(r["raceId"]),
        "driverId": as_int(r["driverId"]),
        "constructorId": as_int(r["constructorId"]),
        "statusId": as_int(r["statusId"]),
    } for r in read_csv("results.csv")]


def qualifying_rows():
    return [{
        "props": compact({
            "qualifyId": as_int(r["qualifyId"]),
            "number": as_int(r["number"]),
            "position": as_int(r["position"]),
            "q1": as_str(r.get("q1")),
            "q2": as_str(r.get("q2")),
            "q3": as_str(r.get("q3")),
        }),
        "raceId": as_int(r["raceId"]),
        "driverId": as_int(r["driverId"]),
        "constructorId": as_int(r["constructorId"]),
    } for r in read_csv("qualifying.csv")]


def pitstop_rows():
    rows = []
    for r in read_csv("pit_stops.csv"):
        race_id, driver_id, stop = as_int(r["raceId"]), as_int(r["driverId"]), as_int(r["stop"])
        rows.append({
            "props": compact({
                "eventId": f"{race_id}:{driver_id}:{stop}",
                "stop": stop,
                "lap": as_int(r["lap"]),
                "time": as_str(r["time"]),
                "duration": as_str(r["duration"]),
                "milliseconds": as_int(r["milliseconds"]),
            }),
            "raceId": race_id,
            "driverId": driver_id,
        })
    return rows


# ----------------------------------------------------------------------------
# Cypher
# ----------------------------------------------------------------------------
CONSTRAINTS = [
    ("Driver", "driverId"),
    ("Constructor", "constructorId"),
    ("Circuit", "circuitId"),
    ("Season", "year"),
    ("Status", "statusId"),
    ("Race", "raceId"),
    ("Result", "resultId"),
    ("Qualifying", "qualifyId"),
    ("PitStop", "eventId"),
]

Q_DRIVER = """
UNWIND $rows AS row
MERGE (n:Driver {driverId: row.driverId})
SET n += row
"""

Q_CONSTRUCTOR = """
UNWIND $rows AS row
MERGE (n:Constructor {constructorId: row.constructorId})
SET n += row
"""

Q_CIRCUIT = """
UNWIND $rows AS row
MERGE (n:Circuit {circuitId: row.circuitId})
SET n += row
"""

Q_SEASON = """
UNWIND $rows AS row
MERGE (n:Season {year: row.year})
"""

Q_STATUS = """
UNWIND $rows AS row
MERGE (n:Status {statusId: row.statusId})
SET n += row
"""

Q_RACE = """
UNWIND $rows AS row
MERGE (r:Race {raceId: row.props.raceId})
SET r += row.props
WITH r, row
MATCH (c:Circuit {circuitId: row.circuitId})
MATCH (s:Season {year: row.year})
MERGE (r)-[:AT_CIRCUIT]->(c)
MERGE (r)-[:IN_SEASON]->(s)
"""

Q_RESULT = """
UNWIND $rows AS row
MERGE (f:Result {resultId: row.props.resultId})
SET f += row.props
WITH f, row
MATCH (ra:Race {raceId: row.raceId})
MATCH (d:Driver {driverId: row.driverId})
MATCH (c:Constructor {constructorId: row.constructorId})
MATCH (s:Status {statusId: row.statusId})
MERGE (f)-[:FOR_RACE]->(ra)
MERGE (f)-[:BY_DRIVER]->(d)
MERGE (f)-[:FOR_CONSTRUCTOR]->(c)
MERGE (f)-[:HAS_STATUS]->(s)
"""

Q_QUALIFYING = """
UNWIND $rows AS row
MERGE (f:Qualifying {qualifyId: row.props.qualifyId})
SET f += row.props
WITH f, row
MATCH (ra:Race {raceId: row.raceId})
MATCH (d:Driver {driverId: row.driverId})
MATCH (c:Constructor {constructorId: row.constructorId})
MERGE (f)-[:FOR_RACE]->(ra)
MERGE (f)-[:BY_DRIVER]->(d)
MERGE (f)-[:FOR_CONSTRUCTOR]->(c)
"""

Q_PITSTOP = """
UNWIND $rows AS row
MERGE (f:PitStop {eventId: row.props.eventId})
SET f += row.props
WITH f, row
MATCH (ra:Race {raceId: row.raceId})
MATCH (d:Driver {driverId: row.driverId})
MERGE (f)-[:FOR_RACE]->(ra)
MERGE (f)-[:BY_DRIVER]->(d)
"""


# ----------------------------------------------------------------------------
# Neo4j helpers
# ----------------------------------------------------------------------------
def _write(session, query, batch):
    # execute_write (driver 5.x) with fallback to write_transaction (driver 4.x)
    fn = getattr(session, "execute_write", None) or session.write_transaction
    fn(lambda tx: tx.run(query, rows=batch).consume())


def load(session, label, query, rows):
    t0 = time.time()
    for i in range(0, len(rows), BATCH_SIZE):
        _write(session, query, rows[i:i + BATCH_SIZE])
    print(f"  {label:<12} {len(rows):>7,} rows   {time.time() - t0:6.1f}s")


def create_constraints(session):
    for label, prop in CONSTRAINTS:
        name = f"{label.lower()}_{prop.lower()}_unique"
        try:  # Neo4j 4.4 / 5.x syntax
            session.run(f"CREATE CONSTRAINT {name} IF NOT EXISTS "
                        f"FOR (n:{label}) REQUIRE n.{prop} IS UNIQUE").consume()
        except Exception:
            try:  # older Neo4j 4.x syntax
                session.run(f"CREATE CONSTRAINT {name} IF NOT EXISTS "
                            f"ON (n:{label}) ASSERT n.{prop} IS UNIQUE").consume()
            except Exception as e:
                print(f"  ! could not create constraint on {label}.{prop}: {e}")
    try:
        session.run("CALL db.awaitIndexes(300)").consume()
    except Exception:
        pass


def graph_counts(session):
    nodes = session.run("MATCH (n) RETURN count(n) AS c").single()["c"]
    rels = session.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"]
    return nodes, rels


def build_graph(driver, database=None):
    session_kwargs = {"database": database} if database else {}
    with driver.session(**session_kwargs) as session:
        print("Creating uniqueness constraints ...")
        create_constraints(session)

        print("Loading entity nodes ...")
        load(session, "Driver", Q_DRIVER, driver_rows())
        load(session, "Constructor", Q_CONSTRUCTOR, constructor_rows())
        load(session, "Circuit", Q_CIRCUIT, circuit_rows())
        load(session, "Season", Q_SEASON, season_rows())
        load(session, "Status", Q_STATUS, status_rows())
        load(session, "Race", Q_RACE, race_rows())

        print("Loading fact nodes ...")
        load(session, "Result", Q_RESULT, result_rows())
        load(session, "Qualifying", Q_QUALIFYING, qualifying_rows())
        load(session, "PitStop", Q_PITSTOP, pitstop_rows())

        nodes, rels = graph_counts(session)
        print(f"Graph now has {nodes:,} nodes and {rels:,} relationships "
              f"(expected 51,113 and 163,510).")
        return nodes, rels


def main():
    start = time.time()
    cfg = read_config()
    driver = GraphDatabase.driver(cfg["URI"], auth=(cfg["USERNAME"], cfg["PASSWORD"]))
    try:
        driver.verify_connectivity()
        build_graph(driver, cfg.get("DATABASE") or None)
    finally:
        driver.close()
    print(f"Done in {time.time() - start:.1f}s")


if __name__ == "__main__":
    main()

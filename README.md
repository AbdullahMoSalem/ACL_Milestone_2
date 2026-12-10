# Formula 1 Knowledge Graph (Neo4j)

Milestone 2 of the Team 64 Formula 1 project for the Advanced Computer Lab course at the German University in Cairo.

This milestone turns the Formula 1 World Championship dataset into a **Neo4j knowledge graph** and answers analytical questions about it with **Cypher** queries. It builds on [Milestone 1 (podium prediction)](https://www.kaggle.com/code/abdullahmohamedsalem/acl-milestone-1-f1-podium-prediction).

**Team 64:** Mariam Ashraf Ali Elhariry · Nedal Sameh Gabr Attia · Abdullah Mohamed Salem · Omar Khaled Ali Maher Ahmed Zaki

## Graph model

**Nodes:** `Driver`, `Constructor`, `Circuit`, `Season`, `Race`, `Result`, `Qualifying`, `PitStop`, `Status`

**Relationships:**

```
(Race)-[:AT_CIRCUIT]->(Circuit)
(Race)-[:IN_SEASON]->(Season)
(Result)-[:FOR_RACE]->(Race)
(Result)-[:BY_DRIVER]->(Driver)
(Result)-[:FOR_CONSTRUCTOR]->(Constructor)
(Result)-[:HAS_STATUS]->(Status)
(Qualifying)-[:FOR_RACE | BY_DRIVER | FOR_CONSTRUCTOR]->(...)
(PitStop)-[:FOR_RACE | BY_DRIVER]->(...)
```

Results, qualifying sessions and pit stops are modelled as their own nodes, so each event links to its race, driver and constructor and can be queried from any direction.

## How the graph is built (`Create_kg.py`)

- Reads the Neo4j connection details from `config.txt`.
- Creates **uniqueness constraints** on every node ID before loading.
- Loads each CSV in batches with `UNWIND` + `MERGE`, so the script is fast and safe to re-run without creating duplicates.
- Skips the dataset's `\N` placeholders and empty values instead of storing them as properties.

## Queries (`queries.txt`)

Five Cypher queries, for example:
- 2021 driver standings: total points and wins per driver
- Constructor reliability 2014–2021: share of classified finishes for teams with at least 100 entries

## Running it

1. Install [Neo4j Desktop](https://neo4j.com/download/), create a local database and start it.
2. Install the driver: `pip install neo4j`
3. Copy `config.example.txt` to `config.txt` and fill in your database password.
4. Build the graph:
   ```bash
   python Create_kg.py
   ```
5. Run the queries in `queries.txt` in Neo4j Browser, or open `Milestone2_F1_KG.ipynb`.

`test_milestone2.py` checks the build and the query results (`python test_milestone2.py --static` runs the checks that don't need a database).

## Data

[Formula 1 World Championship dataset](https://www.kaggle.com/datasets/rohanrao/formula-1-world-championship-1950-2020) by Rohan Rao on Kaggle. The CSVs the script needs are included in this repository.

## Tech

Python · Neo4j · Cypher · graph data modelling

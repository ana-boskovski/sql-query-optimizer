# SQL Query Optimizer

A cost-based SQL query optimizer implemented in Python. The optimizer analyzes SQL queries, estimates operation costs using database statistics, evaluates alternative execution plans and selects the plan with the lowest estimated I/O cost among the generated candidates.

## Architecture

The optimization process consists of four main stages:

| Stage | Description |
|---|---|
| SQL Parsing | Extraction of tables, attributes, predicates, aliases and sorting conditions |
| Query Analysis | Classification of selection and join predicates and construction of join relationships |
| Cost Estimation | Estimation of selectivity, result cardinality and disk block transfers |
| Plan Optimization | Evaluation of join orders, access methods and physical operators |

## Key Features

- SQL parsing and table alias resolution
- Selection and join predicate analysis
- Selectivity and cardinality estimation
- Cost-based index and access method selection
- Single-column and composite index support
- Join-order enumeration
- Evaluation of left-deep and selected bushy join trees
- Memory-aware optimization using available buffer blocks
- External sorting cost estimation
- Intermediate result materialization cost estimation
- Execution plan generation with per-operation and total estimated costs

## Supported Access Methods

- Linear scan
- Hash index
- B+ tree index

## Supported Join Algorithms

- Nested-loop join
- Block nested-loop join
- Index nested-loop join
- Merge join
- Hash join

## Supported SQL Features

- SELECT and FROM clauses
- WHERE clauses with AND-connected predicates
- Table aliases
- Equality and range predicates
- Multi-table joins through WHERE predicates
- ORDER BY with ASC and DESC ordering

## Technologies

- Python
- SQL
- JSON

The implementation uses the Python standard library without external dependencies.

## Project Structure

```text
main.py               Application entry point and plan output
sql_parser.py         SQL query parsing
query_analyzer.py     Predicate analysis and join relationships
estimator.py          Selectivity, cardinality and cost estimation
optimizer.py          Execution plan generation and selection
schema_loader.py      Database schema loading
schema.json           Database schema, statistics and index metadata
query.sql             Input SQL query
```

## Running the Project

### Prerequisites

- Python 3

### Usage

1. Configure the database schema, table statistics, indexes and buffer parameters in `schema.json`.
2. Write the SQL query in `query.sql`.
3. Run the optimizer from the project directory:

```bash
python main.py
```

The optimizer displays the selected execution plan, physical algorithms, estimated result sizes and total cost in disk block transfers.

## Example Query

```sql
SELECT ime
FROM Student, Ispit
WHERE Student.indeks = Ispit.studentIndeks
AND predmetId = 13
AND ocena = 10;
```

For the included database statistics, the optimizer selects the following plan:

| Operation | Algorithm | Estimated Cost |
|---|---|---:|
| Selection | Hash index | 20.2 |
| Join | Index nested-loop join | 74 |
| Projection | On-the-fly projection | 0 |
| **Total** | | **94.2** |

All costs are expressed in disk block transfers.

## Academic Context

Developed as an academic project for the Databases 2 course at the University of Belgrade, School of Electrical Engineering, in 2026.

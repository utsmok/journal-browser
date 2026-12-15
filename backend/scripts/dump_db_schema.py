"""Dump the public schema of a journal-browser database to JSON.

The /data-pipeline page renders the database section from this dump, so the
page cannot drift from the real schema. The script only runs SELECT queries
against pg_catalog; it never writes.

Usage:
    cd backend && uv run python scripts/dump_db_schema.py \
        --dsn postgresql://journal:journal@127.0.0.1:5434/journalbrowser \
        --out ../frontend/lib/data-pipeline-schema.json
    cd ../frontend && npx biome format --write lib/data-pipeline-schema.json

Only base tables are dumped. That excludes the alembic_version bookkeeping
table, and the pg_stat_statements views, which an extension owns.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import asyncpg

TABLES_SQL = """
select c.relname as table_name
from pg_class c
join pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'public' and c.relkind = 'r' and c.relname <> 'alembic_version'
order by c.relname
"""

COLUMNS_SQL = """
select c.relname as table_name, a.attname as column_name,
       replace(format_type(a.atttypid, a.atttypmod), 'character varying', 'varchar') as data_type,
       a.attnotnull as not_null,
       pg_get_expr(ad.adbin, ad.adrelid) as column_default,
       a.attnum as ordinal_position
from pg_class c
join pg_namespace n on n.oid = c.relnamespace
join pg_attribute a on a.attrelid = c.oid and a.attnum > 0 and not a.attisdropped
left join pg_attrdef ad on ad.adrelid = c.oid and ad.adnum = a.attnum
where n.nspname = 'public' and c.relkind = 'r' and c.relname <> 'alembic_version'
order by c.relname, a.attnum
"""

# pg_constraint keeps the column pairs of a composite key side by side in
# conkey and confkey. information_schema loses that pairing, which turns every
# two-column foreign key into four scrambled columns.
KEY_CONSTRAINTS_SQL = """
select c.relname as table_name, con.conname as constraint_name,
       con.contype::text as constraint_type,
       a.attname as column_name, k.ord as ordinal_position
from pg_constraint con
join pg_class c on c.oid = con.conrelid
join pg_namespace n on n.oid = c.relnamespace
cross join lateral unnest(con.conkey) with ordinality as k(attnum, ord)
join pg_attribute a on a.attrelid = con.conrelid and a.attnum = k.attnum
where n.nspname = 'public' and con.contype in ('p', 'u')
order by c.relname, con.conname, k.ord
"""

FOREIGN_KEYS_SQL = """
select c.relname as table_name, con.conname as constraint_name,
       a.attname as column_name, k.ord as ordinal_position,
       rc.relname as foreign_table, b.attname as foreign_column,
       con.confupdtype::text as update_rule, con.confdeltype::text as delete_rule
from pg_constraint con
join pg_class c on c.oid = con.conrelid
join pg_namespace n on n.oid = c.relnamespace
cross join lateral unnest(con.conkey, con.confkey) with ordinality as k(attnum, fattnum, ord)
join pg_class rc on rc.oid = con.confrelid
join pg_attribute a on a.attrelid = con.conrelid and a.attnum = k.attnum
join pg_attribute b on b.attrelid = con.confrelid and b.attnum = k.fattnum
where n.nspname = 'public' and con.contype = 'f'
order by c.relname, con.conname, k.ord
"""

CHECKS_SQL = """
select rel.relname as table_name, con.conname as constraint_name,
       pg_get_constraintdef(con.oid) as definition
from pg_constraint con
join pg_class rel on rel.oid = con.conrelid
join pg_namespace nsp on nsp.oid = rel.relnamespace
where nsp.nspname = 'public' and con.contype = 'c'
order by rel.relname, con.conname
"""

INDEXES_SQL = """
select tablename, indexname, indexdef
from pg_indexes
where schemaname = 'public'
order by tablename, indexname
"""


# pg_constraint stores the referential action as a single letter.
FK_ACTIONS = {
    "a": "NO ACTION",
    "r": "RESTRICT",
    "c": "CASCADE",
    "n": "SET NULL",
    "d": "SET DEFAULT",
}


async def dump(dsn: str) -> dict:
    conn = await asyncpg.connect(dsn)

    async def fetch(sql: str) -> list[asyncpg.Record]:
        return await conn.fetch(sql)

    try:
        tables = await fetch(TABLES_SQL)
        columns = await fetch(COLUMNS_SQL)
        key_constraints = await fetch(KEY_CONSTRAINTS_SQL)
        foreign_keys = await fetch(FOREIGN_KEYS_SQL)
        checks = await fetch(CHECKS_SQL)
        indexes = await fetch(INDEXES_SQL)
    finally:
        await conn.close()

    result: dict[str, dict] = {}
    for row in tables:
        # Every row is a base table; the key stays for the frontend type.
        result[row["table_name"]] = {
            "name": row["table_name"],
            "kind": "table",
            "columns": [],
            "primaryKey": [],
            "uniques": [],
            "foreignKeys": [],
            "checks": [],
            "indexes": [],
        }

    for row in columns:
        table = result.get(row["table_name"])
        if table is None:
            continue
        default = row["column_default"]
        table["columns"].append(
            {
                "name": row["column_name"],
                "type": row["data_type"],
                "nullable": not row["not_null"],
                "default": default,
            }
        )

    for row in key_constraints:
        table = result.get(row["table_name"])
        if table is None:
            continue
        if row["constraint_type"] == "p":
            table["primaryKey"].append(row["column_name"])
        else:
            existing = next(
                (u for u in table["uniques"] if u["name"] == row["constraint_name"]),
                None,
            )
            if existing is None:
                table["uniques"].append(
                    {"name": row["constraint_name"], "columns": [row["column_name"]]}
                )
            else:
                existing["columns"].append(row["column_name"])

    for row in foreign_keys:
        table = result.get(row["table_name"])
        if table is None:
            continue
        existing = next(
            (f for f in table["foreignKeys"] if f["name"] == row["constraint_name"]),
            None,
        )
        if existing is None:
            table["foreignKeys"].append(
                {
                    "name": row["constraint_name"],
                    "columns": [row["column_name"]],
                    "toTable": row["foreign_table"],
                    "toColumns": [row["foreign_column"]],
                    "onUpdate": FK_ACTIONS[row["update_rule"]],
                    "onDelete": FK_ACTIONS[row["delete_rule"]],
                }
            )
        else:
            existing["columns"].append(row["column_name"])
            existing["toColumns"].append(row["foreign_column"])

    for row in checks:
        table = result.get(row["table_name"])
        if table is None:
            continue
        table["checks"].append({"name": row["constraint_name"], "definition": row["definition"]})

    for row in indexes:
        table = result.get(row["tablename"])
        if table is None:
            continue
        table["indexes"].append({"name": row["indexname"], "definition": row["indexdef"]})

    return {
        "generatedAt": datetime.now(UTC).strftime("%Y-%m-%d"),
        "tables": [result[name] for name in sorted(result)],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn", required=True, help="postgresql:// DSN, read-only use")
    parser.add_argument("--out", required=True, help="output JSON path")
    args = parser.parse_args()

    data = asyncio.run(dump(args.dsn))
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, indent=2) + "\n")
    tables = len(data["tables"])
    columns = sum(len(t["columns"]) for t in data["tables"])
    print(f"wrote {out_path}: {tables} tables, {columns} columns")


if __name__ == "__main__":
    main()

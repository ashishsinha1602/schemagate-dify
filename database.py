"""Connection, table list and access rules shared by the two tools.

Two rules run through this file. Anything that cannot be checked is refused, and
a message that reaches the AI never carries the connection details.
"""

import hashlib
import json
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

from schemagate import Catalog, Principal
from schemagate.answer import UnsafeSQL, check_read_only, run_sql
from schemagate.connect import safe_error, with_installed_driver, with_timeout
from schemagate.demo_schema import demo_catalog
from schemagate.scope import check_scope
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, make_url

logger = logging.getLogger(__name__)

# SQLite and DuckDB are left out on purpose: their URL is a path, so it would
# open files on the machine that runs the plugin.
DIALECTS = {"postgresql", "mysql", "mariadb", "mssql", "oracle"}
DRIVERS = {"psycopg", "pymysql", "pymssql", "oracledb"}
CONNECT_SECONDS = 20
QUERY_SECONDS = 60
REREAD_AFTER_SECONDS = 15 * 60
MAX_SQL_CHARS = 20_000
MAX_CELL_CHARS = 1_000
MAX_OPEN_DATABASES = 8


class SetupError(ValueError):
    """A problem the person who set up the plugin has to fix."""


class QueryRefused(ValueError):
    """The query was not run, or the database rejected it."""


@dataclass
class Database:
    catalog: Catalog
    engine: Engine
    dialect: str
    loaded_at: float


_open: dict[str, Database] = {}
_lock = threading.Lock()


def open_database(credentials: dict[str, Any], fresh: bool = False) -> Database:
    """The connected database for these settings, read once and then reused."""
    settings = [
        str(credentials.get(name) or "").strip()
        for name in ("database_url", "schemas", "restricted")
    ]
    key = hashlib.sha256(json.dumps(settings).encode()).hexdigest()
    with _lock:
        found = _open.get(key)
        if found and not fresh and time.monotonic() - found.loaded_at < REREAD_AFTER_SECONDS:
            return found

    database = _load(*settings)

    with _lock:
        replaced = [_open.pop(key)] if key in _open else []
        while len(_open) >= MAX_OPEN_DATABASES:
            oldest = min(_open, key=lambda k: _open[k].loaded_at)
            replaced.append(_open.pop(oldest))
        _open[key] = database
    for old in replaced:
        # Idle connections close now; one that is mid-query finishes first.
        old.engine.dispose()
    return database


def _load(url: str, schemas: str, restricted: str) -> Database:
    if not url:
        raise SetupError("Enter a database URL, or type demo to try the sample database.")

    if url.lower() == "demo":
        catalog = demo_catalog()
        engine = create_engine(catalog._demo_url)
    else:
        engine = _engine(url)
        names = [name.strip() for name in schemas.split(",") if name.strip()]
        try:
            catalog = Catalog().bootstrap(engine, schemas=names or None)
        except Exception as error:
            message = safe_error(error, engine.url.password, url)
            engine.dispose()
            raise SetupError(f"Could not read the database: {message}") from None

    try:
        if not len(list(catalog.objects())):
            raise SetupError(
                "Connected, but this user can see no tables. Check the Schemas "
                "setting and the database user's permissions."
            )
        _restrict(catalog, restricted)
    except SetupError:
        engine.dispose()
        raise
    return Database(catalog, engine, engine.dialect.name, time.monotonic())


def _engine(url: str) -> Engine:
    try:
        parsed = make_url(with_installed_driver(url))
        dialect = parsed.get_backend_name()
        driver = parsed.get_driver_name()
    except Exception:
        raise SetupError(
            "That is not a database URL. Example: "
            "postgresql://user:password@host:5432/database"
        ) from None
    if dialect not in DIALECTS:
        raise SetupError(
            f"{dialect} is not supported. Use PostgreSQL, MySQL, MariaDB, SQL Server or Oracle."
        )
    if driver not in DRIVERS:
        raise SetupError(
            f"The {driver} driver is not included. Remove it from the URL, for "
            f"example {dialect}://user:password@host/database"
        )

    if dialect == "mssql":
        # pymssql has one limit for signing in and another for each query.
        arguments = {"login_timeout": CONNECT_SECONDS, "timeout": QUERY_SECONDS}
    else:
        arguments = with_timeout(str(parsed.get_backend_name()) + "://", {}, CONNECT_SECONDS)
    options = {"postgresql_readonly": True} if dialect == "postgresql" else {}
    engine = create_engine(
        parsed,
        connect_args=arguments,
        execution_options=options,
        pool_pre_ping=True,
        pool_recycle=900,
        pool_size=2,
        hide_parameters=True,
    )
    if dialect in ("mysql", "mariadb"):

        @event.listens_for(engine, "connect")
        def _read_only(connection, _record):
            with connection.cursor() as cursor:
                cursor.execute("SET SESSION TRANSACTION READ ONLY")

    return engine


def _restrict(catalog: Catalog, text: str) -> None:
    """Apply `table: role, role; table.column: role`.

    A name that matches nothing is an error. Accepting a typo would leave the
    table it was meant to protect open.
    """
    for entry in text.replace("\n", ";").split(";"):
        if not entry.strip():
            continue
        name, colon, roles_text = entry.rpartition(":")
        name = name.strip()
        roles = split_roles(roles_text)
        if not colon or not name or not roles:
            raise SetupError(
                f"Could not understand the restriction {entry.strip()!r}. Write it as "
                "table: role, or table.column: role"
            )

        wanted = name.lower()
        table, _, column = wanted.rpartition(".")
        matched = False
        for doc in list(catalog.objects()):
            names = {doc.qname.lower(), doc.name.lower()}
            if wanted in names:
                catalog.restrict(doc.qname, roles)
                matched = True
            if table in names:
                for found in [c.name for c in doc.columns if c.name.lower() == column]:
                    catalog.restrict_column(doc.qname, found, roles)
                    matched = True
        if not matched:
            raise SetupError(
                f"The restriction names {name!r}, but no table or column has that name."
            )


def split_roles(text: Any) -> list[str]:
    return [role.strip() for role in str(text or "").split(",") if role.strip()]


def caller(roles: Any) -> Principal:
    """The app's user. With no role, only tables without a restriction are visible."""
    return Principal("dify:user", roles=frozenset(split_roles(roles)))


def select(database: Database, question: str, top_k: int, who: Principal):
    # reranker=False: choosing tables never calls a model.
    return database.catalog.select(question, top_k=top_k, principal=who, reranker=False)


def query(database: Database, sql: str, limit: int, who: Principal) -> dict[str, Any]:
    """Check one query, run it, and return plain JSON values."""
    if len(sql) > MAX_SQL_CHARS:
        raise QueryRefused(f"The query is too long (limit {MAX_SQL_CHARS} characters).")
    try:
        sql = check_read_only(sql, database.dialect)
    except UnsafeSQL as error:
        raise QueryRefused(f"Only one read-only SELECT is allowed: {error}") from None
    denied = check_scope(database.catalog, sql, who, database.dialect)
    if denied:
        raise QueryRefused(denied)

    try:
        database.engine.connect().close()
    except Exception:
        # This message names the host and user, so it stays in the log.
        logger.warning("schemagate could not connect to the database")
        raise QueryRefused("Could not connect to the database.") from None

    try:
        # One extra row tells us whether there are more.
        columns, rows = run_sql(database.engine, sql, limit=limit + 1, timeout=QUERY_SECONDS)
    except Exception as error:
        # The database's own words let the AI correct the query. The access check
        # has already passed, so they can only describe what this user may read.
        reason = str(getattr(error, "orig", None) or error).strip().splitlines()
        first = reason[0] if reason else type(error).__name__
        raise QueryRefused(f"The database rejected this query: {first[:500]}") from None

    return {
        "columns": [str(column) for column in columns],
        "rows": [[_plain(value) for value in row] for row in rows[:limit]],
        "row_count": min(len(rows), limit),
        "more_rows": len(rows) > limit,
    }


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if value == value and abs(value) != float("inf") else str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<{len(bytes(value))} bytes>"
    text = str(value)
    return text if len(text) <= MAX_CELL_CHARS else text[:MAX_CELL_CHARS] + "..."


def whole_number(value: Any, default: int, highest: int) -> int:
    try:
        return max(1, min(int(float(value)), highest))
    except (TypeError, ValueError, OverflowError):
        return default

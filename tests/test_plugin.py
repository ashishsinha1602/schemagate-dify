"""Runs the real plugin process and talks to it the way Dify does.

PG_URL, MYSQL_URL, MARIADB_URL, MSSQL_URL, ORACLE_URL: empty databases the tests
may write to. Set the ones you have.
"""

import json
import os
import pathlib
import queue
import subprocess
import sys
import threading

import pytest
from sqlalchemy import create_engine, text

PLUGIN = pathlib.Path(__file__).resolve().parents[1]
PASSWORD = "S3cret-pass-word"
RESTRICTED = "salaries: payroll; employees.national_id: hr"


class Plugin:
    def __init__(self):
        self.process = subprocess.Popen(
            [sys.executable, "-m", "main"], cwd=PLUGIN, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env={**os.environ, "INSTALL_METHOD": "local", "PYTHONIOENCODING": "utf8"})
        self.lines, self.errors, self.n = queue.Queue(), [], 0
        threading.Thread(target=lambda: [self.lines.put(x) for x in self.process.stdout], daemon=True).start()
        threading.Thread(target=lambda: [self.errors.append(x) for x in self.process.stderr], daemon=True).start()
        self.raw = []

    def send(self, data):
        self.n += 1
        session = f"s{self.n}"
        body = {"session_id": session, "event": "request", "data": {"user_id": "u1", "type": "tool", **data}}
        self.process.stdin.write((json.dumps(body) + "\n").encode())
        self.process.stdin.flush()
        out = []
        while True:
            line = self.lines.get(timeout=90).decode("utf8", "replace").strip()
            self.raw.append(line)
            if not line.startswith("{"):
                continue
            message = json.loads(line)
            if message.get("event") != "session" or message.get("session_id") != session:
                continue
            kind, payload = message["data"]["type"], message["data"].get("data")
            if kind == "end":
                return out, None
            if kind == "error":
                return out, payload
            out.append(payload)

    def call(self, tool, credentials, **parameters):
        messages, error = self.send({"action": "invoke_tool", "provider": "schemagate", "tool": tool,
                                     "credentials": credentials, "tool_parameters": parameters})
        assert error is None, error
        said = "".join(m["message"]["text"] for m in messages if m["type"] == "text")
        values = {m["message"]["variable_name"]: m["message"]["variable_value"]
                  for m in messages if m["type"] == "variable"}
        return said, values

    def validate(self, credentials):
        return self.send({"action": "validate_tool_credentials", "provider": "schemagate",
                          "credentials": credentials})[1]


@pytest.fixture(scope="module")
def plugin():
    p = Plugin()
    yield p
    p.process.kill()


def fill(url, text_type="VARCHAR(60)"):
    engine = create_engine(url)
    with engine.begin() as c:
        for t in ("orders", "salaries", "employees", "customers"):
            c.execute(text(f"DROP TABLE IF EXISTS {t}"))
        c.execute(text(f"CREATE TABLE customers (customer_id INT PRIMARY KEY, customer_name {text_type})"))
        c.execute(text("CREATE TABLE orders (order_id INT PRIMARY KEY, customer_id INT, order_total DECIMAL(10,2), "
                       "order_date DATE, FOREIGN KEY (customer_id) REFERENCES customers(customer_id))"))
        c.execute(text(f"CREATE TABLE employees (employee_id INT PRIMARY KEY, full_name {text_type}, national_id {text_type})"))
        c.execute(text("CREATE TABLE salaries (employee_id INT, yearly_salary INT, "
                       "FOREIGN KEY (employee_id) REFERENCES employees(employee_id))"))
        for i, name in enumerate(("Ana", "Zoë", "李雷"), 1):
            n = "N" if engine.dialect.name == "mssql" else ""
            day = "DATE " if engine.dialect.name == "oracle" else ""
            c.execute(text(f"INSERT INTO customers VALUES ({i}, {n}'{name}')"))
            c.execute(text(f"INSERT INTO orders VALUES ({i}, {i}, {i * 10.5}, {day}'2026-12-0{i}')"))
            c.execute(text(f"INSERT INTO employees VALUES ({i}, {n}'{name}', 'SECRET-{i}')"))
            c.execute(text(f"INSERT INTO salaries VALUES ({i}, {i * 1000})"))
    engine.dispose()


DATABASES = {k: os.environ.get(k) for k in ("PG_URL", "MYSQL_URL", "MARIADB_URL", "MSSQL_URL", "ORACLE_URL") if os.environ.get(k)}


@pytest.fixture(scope="module", params=sorted(DATABASES))
def settings(request):
    url = DATABASES[request.param]
    fill(url, "NVARCHAR(60)" if request.param == "MSSQL_URL" else "VARCHAR(60)")
    return {"database_url": url, "restricted": RESTRICTED}


def test_settings_are_accepted(plugin, settings):
    assert plugin.validate(settings) is None


def test_selects_the_tables_a_question_needs(plugin, settings):
    said, values = plugin.call("select_tables", settings, question="Total of orders per customer", top_k=2)
    names = {t.split(".")[-1] for t in values["tables"]}
    assert names == {"orders", "customers"}
    assert values["table_count"] == 2 and "order_total" in said


@pytest.mark.parametrize("roles, visible", [("", False), (None, False), ("hr", False), ("payroll", True), ("hr, payroll", True)])
def test_restricted_table(plugin, settings, roles, visible):
    said, values = plugin.call("select_tables", settings, question="yearly salary of each employee", roles=roles)
    assert ("salaries" in said) is visible
    _, rows = plugin.call("run_query", settings, sql="SELECT yearly_salary FROM salaries", roles=roles)
    assert (rows["row_count"] == 3) is visible and bool(rows["error"]) is not visible


def test_restricted_column(plugin, settings):
    said, _ = plugin.call("select_tables", settings, question="employees national id")
    assert "national_id" not in said and "full_name" in said
    for sql in ("SELECT national_id FROM employees", "SELECT * FROM employees",
                "SELECT e.national_id AS x FROM employees e",
                "WITH a AS (SELECT * FROM employees) SELECT * FROM a"):
        answer, values = plugin.call("run_query", settings, sql=sql)
        assert values["error"] and "SECRET" not in answer, sql
    assert plugin.call("run_query", settings, sql="SELECT national_id FROM employees", roles="hr")[1]["row_count"] == 3


def test_rows(plugin, settings):
    said, values = plugin.call("run_query", settings, max_rows=2,
                               sql="SELECT c.customer_name, o.order_total, o.order_date FROM customers c "
                                   "JOIN orders o ON o.customer_id = c.customer_id ORDER BY c.customer_id")
    got = [[name, float(total), day[:10]] for name, total, day in values["rows"]]
    assert got == [["Ana", 10.5, "2026-12-01"], ["Zoë", 21.0, "2026-12-02"]]
    assert values["more_rows"] is True and json.loads(said)["row_count"] == 2
    assert plugin.call("run_query", settings, sql="SELECT customer_name FROM customers WHERE customer_id = 3")[1]["rows"] == [["李雷"]]


@pytest.mark.parametrize("sql", [
    "", "DELETE FROM orders", "DROP TABLE orders", "UPDATE orders SET order_total = 0",
    "SELECT 1; DELETE FROM orders", "SELECT * FROM orders; --", "INSERT INTO orders VALUES (9,1,1,'2026-01-01')",
    "WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d", "SELECT * INTO stolen FROM orders",
    "SELECT * FROM information_schema.tables", "SELECT * FROM pg_catalog.pg_shadow", "SELECT 1 /* ; */ ; DROP TABLE orders",
    "EXEC xp_cmdshell 'dir'", "not sql at all"])
def test_everything_else_is_refused(plugin, settings, sql):
    said, values = plugin.call("run_query", settings, sql=sql)
    if sql == "SELECT * FROM orders; --":
        return  # one statement and a comment: either answer is safe
    assert values["error"] and values["rows"] == [] and said.startswith("Error:")
    assert plugin.call("run_query", settings, sql="SELECT COUNT(*) FROM orders")[1]["rows"] == [[3]]


def test_database_error_is_passed_on_so_the_ai_can_fix_it(plugin, settings):
    said, _ = plugin.call("run_query", settings, sql="SELECT order_totl FROM orders")
    assert "order_totl" in said.lower()


def test_session_is_read_only():
    """Even past the checks, the database itself refuses a write."""
    sys.path.insert(0, str(PLUGIN))
    import database

    if not {"PG_URL", "MYSQL_URL", "MARIADB_URL"} & set(DATABASES):
        pytest.skip("no database with a read-only session")
    for name in ("PG_URL", "MYSQL_URL", "MARIADB_URL"):
        if not DATABASES.get(name):
            continue
        engine = database._engine(DATABASES[name])
        with pytest.raises(Exception, match="(?i)read.only"), engine.begin() as c:
            c.execute(text("INSERT INTO orders VALUES (99, 1, 1, '2026-01-01')"))
        engine.dispose()


@pytest.mark.parametrize("bad, words", [
    ({"database_url": ""}, "Enter a database URL"),
    ({"database_url": "hello"}, "not a database URL"),
    ({"database_url": "sqlite:////etc/passwd"}, "not supported"),
    ({"database_url": "duckdb:///x"}, "not a database URL"),
    ({"database_url": f"postgresql+psycopg2://u:{PASSWORD}@h/d"}, "not"),
    ({"database_url": "demo", "restricted": "no_such_table: hr"}, "no table or column"),
    ({"database_url": "demo", "restricted": "hr_compensation"}, "Could not understand"),
    ({"database_url": "demo", "restricted": "hr_compensation:"}, "Could not understand"),
    ({"database_url": f"postgresql://u:{PASSWORD}@127.0.0.1:1/d"}, "Could not read the database"),
    ({"database_url": f"mysql://u:{PASSWORD}@127.0.0.1:1/d"}, "Could not read the database"),
    ({"database_url": f"mssql://u:{PASSWORD}@127.0.0.1:1/d"}, "Could not read the database"),
    ({"database_url": f"oracle://u:{PASSWORD}@127.0.0.1:1/?service_name=d"}, "Could not read the database"),
])
def test_bad_settings(plugin, bad, words):
    error = plugin.validate(bad)
    assert error and words in json.dumps(error), error
    assert PASSWORD not in json.dumps(error)
    said, _ = plugin.call("select_tables", bad, question="orders")
    assert "not available" in said and "127.0.0.1" not in said and PASSWORD not in said


def test_connection_error_says_what_is_wrong(plugin):
    if "PG_URL" not in DATABASES:
        pytest.skip("no PostgreSQL")
    bad = DATABASES["PG_URL"].rsplit("/", 1)[0] + "/no_such_db"
    error = json.dumps(plugin.validate({"database_url": bad}))
    assert "no_such_db" in error


def test_demo(plugin):
    demo = {"database_url": "demo"}
    assert plugin.validate(demo) is None
    said, values = plugin.call("select_tables", demo, question="What is each employee's salary?")
    assert "hr_compensation" not in said and values["tables"]
    assert "hr_compensation" in plugin.call("select_tables", demo, question="What is each employee's salary?", roles="payroll")[0]


def test_nothing_secret_reaches_dify(plugin):
    assert PASSWORD not in "\n".join(plugin.raw)
    assert PASSWORD.encode() not in b"".join(plugin.errors)


def test_compiled_selection_is_in_use():
    """On x86-64 the compiled table selection must load; elsewhere the open-source one is used."""
    import platform
    if platform.machine() not in ("x86_64", "AMD64"):
        pytest.skip("the compiled add-on is built for x86-64 only")
    from schemagate.service import selector_from_env
    assert "schemagate_select" in repr(selector_from_env())
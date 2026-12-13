# schemagate

Ask questions of a large SQL database from a Dify agent or workflow, without putting the whole schema in the prompt.

The plugin has two tools:

- **Select tables** takes a question and returns the definitions of the few tables it needs, out of the ones this user may read.
- **Run read-only query** runs one `SELECT` and returns the rows. Writes are refused, and so are tables and columns the user may not read.

Choosing the tables runs inside the plugin and makes no model call. On x86-64 servers it uses schemagate-select, a compiled table-selection add-on from PyPI by the same author, which also runs inside the plugin and sends nothing anywhere. Elsewhere the open-source selection is used.

Source code: https://github.com/ashishsinha1602/schemagate-dify

Contact: support@schemagate.app

## Set up

1. Create a **read-only user** in your database.
2. Install the plugin and open its settings.
3. Enter the settings below and save. Saving connects to the database and reads the list of tables.

| Setting | Required | What to enter |
|---|---|---|
| Database URL | Yes | For example `postgresql://user:password@host:5432/database`. Enter `demo` to try a small sample database. |
| Schemas | No | Schemas to use, separated by commas. Empty means the default schema. |
| Restricted tables and columns | No | Who may read what, for example `salaries: payroll; employees.ssn: hr, payroll`. |

Dify must be able to reach the database. On Dify Cloud that means the database accepts connections from the internet.

### Database URLs

| Database | URL |
|---|---|
| PostgreSQL | `postgresql://user:password@host:5432/database` |
| MySQL or MariaDB | `mysql://user:password@host:3306/database` |
| SQL Server | `mssql://user:password@host:1433/database` |
| Oracle | `oracle://user:password@host:1521/?service_name=service` |

If the password has characters such as `@`, `/` or `:`, write them in URL form (`%40`, `%2F`, `%3A`).

## Use it in an agent

1. Add both tools to the agent.
2. In each tool's settings, fill in **User's roles** if you restricted anything. The AI cannot see or change this setting.
3. Add this to the agent's instructions:

```
To answer a question about data, call select_tables first. Write one SELECT that uses
only the tables and columns it returned, then call run_query. If run_query returns an
error, correct the SQL and try again. If the tables cannot answer the question, say so.
```

## Use it in a workflow

1. **Select tables**, with the user's question.
2. **LLM** node: ask for one SQL `SELECT`, and give it the question and the `text` output of step 1.
3. **Run read-only query**, with the SQL from step 2.

Run read-only query also returns `columns`, `rows`, `row_count`, `more_rows` and `error` as separate outputs. `error` is empty when the query ran, so an IF/ELSE node can send a failed query back to the LLM.

## Who can read what

- A table or column you did not restrict is open to everyone who uses the app.
- Someone without the right role does not get a restricted table or column from Select tables, and a query that names it is refused.
- `SELECT *` on a table with a column hidden from the user is refused. Name the columns instead.
- A restriction that matches no table or column stops the settings from saving, so a typo cannot leave a table open.
- A view is its own object. If a view shows data from a restricted table, restrict the view too.

This controls what the AI can see and run through this plugin. It does not replace permissions in the database, so still use a read-only user that can reach only what the app needs.

## Limits

- One `SELECT` at a time, up to 60 seconds.
- 50 rows by default, 500 at most. Text longer than 1,000 characters is cut.
- The list of tables is read again after 15 minutes. Save the settings again to refresh it sooner.
- SQLite files are not supported, because the URL would open files on the machine that runs the plugin.

## License

Apache-2.0

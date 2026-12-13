# Privacy Policy

## What the plugin handles

- **Connection settings** you enter: the database URL (with its user name and password), the schemas and the restrictions. Dify stores them. The plugin uses them only to connect to your database.
- **Table and column names, types and comments** from your database. The plugin keeps them in memory so it can choose tables.
- **Questions and SQL** sent to the tools. Questions are matched against table names inside the plugin. SQL is sent to your database to run.
- **Query results**, which go from your database to Dify as the tool's output. They may include personal data if your tables do.

## What the plugin does not do

- It does not send anything to the plugin's author or to any third party.
- It does not call an AI model.
- The compiled table-selection add-on (schemagate-select) runs inside the plugin. It receives the question and the names of the tables and columns this user may read, and sends nothing anywhere.
- It does not write your data, questions, SQL or settings to disk. The `demo` database is a temporary file that holds only made-up sample data.

## Where the data goes

The plugin connects only to the database whose URL you enter. It returns table definitions and query results to Dify, and Dify passes them to the AI model you chose for your app. That model provider's policy and Dify's policy apply from there.

## How long data is kept

Table and column names stay in memory until the plugin stops or newer ones replace them. Query results are not kept.

## Contact

support@schemagate.app

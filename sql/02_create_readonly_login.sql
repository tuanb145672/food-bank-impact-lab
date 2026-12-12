/* 02_create_readonly_login.sql
   Creates the read-only login/user mcp_reader for the gateway.
   - SELECT on schema [mcp] only. NOT in db_datareader. No server roles. No other databases.
   - Writes and DDL explicitly DENIED at the database level.
   - Idempotent. SQL Server 2012 compatible. Rollback: 02_rollback.sql

   Run with sqlcmd so the password never lands in a file:
     sqlcmd -S <server> -d <PrimariusDb> -E -i 02_create_readonly_login.sql -v MCP_READER_PASSWORD="<strong password>"
   (Or use a Windows service account instead of a SQL login: see the note at the bottom.)
*/
SET NOCOUNT ON;
GO
USE [master];
GO
IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = N'mcp_reader')
    CREATE LOGIN [mcp_reader] WITH PASSWORD = N'$(MCP_READER_PASSWORD)',
        CHECK_POLICY = ON, CHECK_EXPIRATION = OFF, DEFAULT_DATABASE = [master];
GO
-- No access to anything server-wide.
DENY VIEW ANY DATABASE TO [mcp_reader];
GO
-- Switch to the Primarius database (sqlcmd -d sets it; the dev stack uses PrimariusDev).
USE [$(PRIMARIUS_DB)];
GO
IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = N'mcp_reader')
    CREATE USER [mcp_reader] FOR LOGIN [mcp_reader] WITH DEFAULT_SCHEMA = [mcp];
GO
-- Make sure it isn't in any broad role.
IF IS_ROLEMEMBER(N'db_datareader', N'mcp_reader') = 1 EXEC sp_droprolemember N'db_datareader', N'mcp_reader';
IF IS_ROLEMEMBER(N'db_datawriter', N'mcp_reader') = 1 EXEC sp_droprolemember N'db_datawriter', N'mcp_reader';
IF IS_ROLEMEMBER(N'db_owner',      N'mcp_reader') = 1 EXEC sp_droprolemember N'db_owner',      N'mcp_reader';
GO
-- The only thing it may do: read the curated views.
GRANT SELECT ON SCHEMA::[mcp] TO [mcp_reader];
GO
-- Deny writes and DDL at the database level (DENY beats any GRANT added later by mistake).
DENY INSERT, UPDATE, DELETE, ALTER, EXECUTE, REFERENCES TO [mcp_reader];
DENY CREATE TABLE, CREATE PROCEDURE, CREATE VIEW, CREATE FUNCTION, CREATE SCHEMA TO [mcp_reader];
-- No direct reads of the raw tables either: views only.
DENY SELECT ON SCHEMA::[dbo] TO [mcp_reader];
GO
/* Windows service account instead of a SQL login (preferred on a domain):
     CREATE LOGIN [DOMAIN\svc-mcp-gateway] FROM WINDOWS;
   then run the database part above with that name in place of [mcp_reader],
   and set MSSQL_USER / leave MSSQL_PASSWORD empty + use Trusted_Connection in the gateway. */

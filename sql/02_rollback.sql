/* 02_rollback.sql: removes the mcp_reader user and login. Changes no Primarius data. Idempotent.
   sqlcmd -S <server> -d <PrimariusDb> -E -i 02_rollback.sql -v PRIMARIUS_DB=<PrimariusDb> */
SET NOCOUNT ON;
GO
USE [$(PRIMARIUS_DB)];
GO
IF EXISTS (SELECT 1 FROM sys.database_principals WHERE name = N'mcp_reader') DROP USER [mcp_reader];
GO
USE [master];
GO
IF EXISTS (SELECT 1 FROM sys.server_principals WHERE name = N'mcp_reader') DROP LOGIN [mcp_reader];
GO

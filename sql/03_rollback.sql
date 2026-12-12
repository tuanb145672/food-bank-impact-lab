/* 03_rollback.sql: stops and removes the write-attempt event session. Idempotent.
   The .xel files stay on disk for the record; delete them by hand if wanted. */
SET NOCOUNT ON;
GO
IF EXISTS (SELECT 1 FROM sys.server_event_sessions WHERE name = N'mcp_write_attempts')
    DROP EVENT SESSION [mcp_write_attempts] ON SERVER;
GO

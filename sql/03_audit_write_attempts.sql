/* 03_audit_write_attempts.sql
   Extended Events session that records, at the database, any permission-denied error for
   mcp_reader and any batch from mcp_reader that tries to write. This catches write attempts even
   if someone bypasses the gateway's own checks.
   - Uses Extended Events, not a Database Audit Specification, because on SQL Server 2012 those
     need Enterprise edition. Works on 2012 Standard and later.
   - Changes no Primarius data. Idempotent. Rollback: 03_rollback.sql
   - Writes .xel files to $(AUDIT_DIR) (a folder the SQL Server service account can write to).

   Errors captured: 229 (permission denied on object), 230 (on column), 262 (CREATE denied),
   297 (user doesn't have permission), 3906 (database is read-only).

   To show these on the gateway's admin page, export them to CSV in DB_AUDIT_DIR with
   04_export_write_attempts.sql (a SQL Agent job every few minutes works well).
*/
SET NOCOUNT ON;
GO
IF EXISTS (SELECT 1 FROM sys.server_event_sessions WHERE name = N'mcp_write_attempts')
    DROP EVENT SESSION [mcp_write_attempts] ON SERVER;
GO
CREATE EVENT SESSION [mcp_write_attempts] ON SERVER
ADD EVENT sqlserver.error_reported (
    ACTION (sqlserver.username, sqlserver.client_hostname, sqlserver.client_app_name,
            sqlserver.database_name, sqlserver.sql_text)
    WHERE ([sqlserver].[username] = N'mcp_reader'
           AND ([error_number] = (229) OR [error_number] = (230) OR [error_number] = (262)
                OR [error_number] = (297) OR [error_number] = (3906)))
),
ADD EVENT sqlserver.sql_batch_starting (
    ACTION (sqlserver.username, sqlserver.client_hostname, sqlserver.client_app_name, sqlserver.database_name)
    WHERE ([sqlserver].[username] = N'mcp_reader'
           AND ([sqlserver].[like_i_sql_unicode_string]([batch_text], N'%INSERT %')
             OR [sqlserver].[like_i_sql_unicode_string]([batch_text], N'%UPDATE %')
             OR [sqlserver].[like_i_sql_unicode_string]([batch_text], N'%DELETE %')
             OR [sqlserver].[like_i_sql_unicode_string]([batch_text], N'%MERGE %')
             OR [sqlserver].[like_i_sql_unicode_string]([batch_text], N'%DROP %')
             OR [sqlserver].[like_i_sql_unicode_string]([batch_text], N'%ALTER %')
             OR [sqlserver].[like_i_sql_unicode_string]([batch_text], N'%CREATE %')
             OR [sqlserver].[like_i_sql_unicode_string]([batch_text], N'%TRUNCATE %')
             OR [sqlserver].[like_i_sql_unicode_string]([batch_text], N'%EXEC%')))
)
ADD TARGET package0.event_file (
    SET filename = N'$(AUDIT_DIR)\mcp_write_attempts.xel', max_file_size = (50), max_rollover_files = (20)
)
WITH (MAX_DISPATCH_LATENCY = 5 SECONDS, STARTUP_STATE = ON);
GO
ALTER EVENT SESSION [mcp_write_attempts] ON SERVER STATE = START;
GO

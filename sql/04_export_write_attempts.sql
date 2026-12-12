/* 04_export_write_attempts.sql
   Reads the write-attempt .xel files so they can be saved as CSV for the gateway's admin page.
   Run as a DBA login (needs VIEW SERVER STATE), NOT as mcp_reader. Read-only. Example:
     sqlcmd -S <server> -E -i 04_export_write_attempts.sql -v AUDIT_DIR="D:\mcp_audit" -s"," -W -h -1 ^
       -o "\\gateway-host\mcp_db_audit\db_write_attempts.csv"
   Output columns: ts_utc, user, event, error_number, statement
*/
SET NOCOUNT ON;
SELECT
    CONVERT(varchar(23), x.value('(event/@timestamp)[1]', 'datetime2'), 126)          AS ts_utc,
    x.value('(event/action[@name="username"]/value)[1]', 'nvarchar(128)')               AS [user],
    x.value('(event/@name)[1]', 'nvarchar(60)')                                          AS event,
    x.value('(event/data[@name="error_number"]/value)[1]', 'int')                        AS error_number,
    REPLACE(REPLACE(COALESCE(x.value('(event/action[@name="sql_text"]/value)[1]', 'nvarchar(2000)'),
                             x.value('(event/data[@name="batch_text"]/value)[1]', 'nvarchar(2000)')),
                    CHAR(13), ' '), CHAR(10), ' ')                                       AS statement
FROM (
    SELECT CAST(event_data AS xml) AS x
    FROM sys.fn_xe_file_target_read_file(N'$(AUDIT_DIR)\mcp_write_attempts*.xel', NULL, NULL, NULL)
) AS e
ORDER BY ts_utc;

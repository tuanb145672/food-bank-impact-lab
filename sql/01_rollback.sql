/* 01_rollback.sql: removes the mcp views and schema. Changes no Primarius data. Idempotent. */
SET NOCOUNT ON;
GO
IF OBJECT_ID(N'mcp.available_food', N'V') IS NOT NULL DROP VIEW mcp.available_food;
GO
IF OBJECT_ID(N'mcp.orders', N'V') IS NOT NULL DROP VIEW mcp.orders;
GO
IF OBJECT_ID(N'mcp.order_lines', N'V') IS NOT NULL DROP VIEW mcp.order_lines;
GO
IF OBJECT_ID(N'mcp.delivery_sheets', N'V') IS NOT NULL DROP VIEW mcp.delivery_sheets;
GO
IF OBJECT_ID(N'mcp.partners', N'V') IS NOT NULL DROP VIEW mcp.partners;
GO
IF OBJECT_ID(N'mcp.distribution_calendar', N'V') IS NOT NULL DROP VIEW mcp.distribution_calendar;
GO
IF OBJECT_ID(N'mcp.inventory', N'V') IS NOT NULL DROP VIEW mcp.inventory;
GO
IF EXISTS (SELECT 1 FROM sys.schemas WHERE name = N'mcp') DROP SCHEMA mcp;
GO

/* 01_create_mcp_schema_and_views.sql
   Creates schema [mcp] with curated, read-only VIEWS over Primarius tables.
   - Changes NO data in Primarius. Only adds a schema and views.
   - Idempotent: safe to run more than once. SQL Server 2012 compatible (no CREATE OR ALTER).
   - Rollback: 01_rollback.sql

   DBA: the FROM clauses below point at the DEV tables (dbo.<export name>), loaded from the sample
   CSVs. Each view is marked  >>> DBA MAP <<< . Replace the dev table and column names with the
   real Primarius tables/columns, keeping the view's output column names the same so the gateway
   works unchanged. Leave out anything private: partner phone numbers, private partner addresses,
   anything about neighbors/clients, donor names or contact details.

   The schema is owned by dbo, so ownership chaining lets mcp_reader read the views
   without any permission on the underlying tables.
*/
SET NOCOUNT ON;
GO
IF NOT EXISTS (SELECT 1 FROM sys.schemas WHERE name = N'mcp')
    EXEC (N'CREATE SCHEMA mcp AUTHORIZATION dbo');
GO

-- mcp.available_food: What partners can order on the portal right now (Available Food List).
-- >>> DBA MAP <<< replace dbo.[p3_available_food_list] (dev table from p3_available_food_list.csv) with the real Primarius source.
IF OBJECT_ID(N'mcp.available_food', N'V') IS NULL
    EXEC (N'CREATE VIEW mcp.available_food AS SELECT 1 AS placeholder');
GO
ALTER VIEW mcp.available_food AS
SELECT
    [item_code],
    [description],
    [category],
    [storage],
    [packing],
    [unit],
    [weight_per_case_lb],
    [cases_available],
    [no_cost_to_partner],
    [limit_per_agency_cases]
FROM dbo.[p3_available_food_list];
GO

-- mcp.orders: Portal orders, one row per order. comment_box is free text typed by partners.
-- >>> DBA MAP <<< replace dbo.[p3_orders] (dev table from p3_orders.csv) with the real Primarius source.
IF OBJECT_ID(N'mcp.orders', N'V') IS NULL
    EXEC (N'CREATE VIEW mcp.orders AS SELECT 1 AS placeholder');
GO
ALTER VIEW mcp.orders AS
SELECT
    [order_no],
    [partner_id],
    [placed_at],
    [requested_date],
    [delivery_or_pickup],
    [time_partner_chose],
    [status],
    [comment_box],
    [lines],
    [total_cases_ordered],
    [approx_lbs_ordered]
FROM dbo.[p3_orders];
GO

-- mcp.order_lines: Every line on every order and what happened to it (ok, reduced, removed, short at pick, added from comment).
-- >>> DBA MAP <<< replace dbo.[p3_order_lines] (dev table from p3_order_lines.csv) with the real Primarius source.
IF OBJECT_ID(N'mcp.order_lines', N'V') IS NULL
    EXEC (N'CREATE VIEW mcp.order_lines AS SELECT 1 AS placeholder');
GO
ALTER VIEW mcp.order_lines AS
SELECT
    [order_no],
    [item_code],
    [description],
    [storage],
    [cases_ordered],
    [cases_released],
    [cases_picked],
    [line_result],
    [removal_reason]
FROM dbo.[p3_order_lines];
GO

-- mcp.delivery_sheets: Printed delivery sheets: the time the partner chose vs the two-hour window the driver works to.
-- >>> DBA MAP <<< replace dbo.[p3_delivery_sheets] (dev table from p3_delivery_sheets.csv) with the real Primarius source.
IF OBJECT_ID(N'mcp.delivery_sheets', N'V') IS NULL
    EXEC (N'CREATE VIEW mcp.delivery_sheets AS SELECT 1 AS placeholder');
GO
ALTER VIEW mcp.delivery_sheets AS
SELECT
    [date],
    [driver],
    [stop_type],
    [who],
    [order_no],
    [time_partner_chose],
    [window_given],
    [pallets_dry],
    [pallets_refrigerated],
    [pallets_frozen],
    [handwritten_note]
FROM dbo.[p3_delivery_sheets];
GO

-- mcp.partners: Partner agencies by ID. No phone numbers or private addresses.
-- >>> DBA MAP <<< replace dbo.[shared_partners] (dev table from shared_partners.csv) with the real Primarius source.
IF OBJECT_ID(N'mcp.partners', N'V') IS NULL
    EXEC (N'CREATE VIEW mcp.partners AS SELECT 1 AS placeholder');
GO
ALTER VIEW mcp.partners AS
SELECT
    [partner_id],
    [label],
    [type],
    [zip],
    [town],
    [orders_placed_by],
    [gets_food_by],
    [usual_order_days],
    [distribution_days],
    [families_per_week],
    [has_cooler],
    [has_freezer],
    [cold_storage_pallets],
    [dry_storage_pallets]
FROM dbo.[shared_partners];
GO

-- mcp.distribution_calendar: Partner distribution schedule.
-- >>> DBA MAP <<< replace dbo.[shared_distribution_calendar] (dev table from shared_distribution_calendar.csv) with the real Primarius source.
IF OBJECT_ID(N'mcp.distribution_calendar', N'V') IS NULL
    EXEC (N'CREATE VIEW mcp.distribution_calendar AS SELECT 1 AS placeholder');
GO
ALTER VIEW mcp.distribution_calendar AS
SELECT
    [date],
    [weekday],
    [partner_id],
    [distribution_type],
    [zip],
    [start_time],
    [food_drop_time],
    [expected_households],
    [pallets_planned],
    [cancelled],
    [cancel_reason]
FROM dbo.[shared_distribution_calendar];
GO

-- mcp.inventory: Pallets in the warehouse with storage, location and estimated days left.
-- >>> DBA MAP <<< replace dbo.[p1_inventory_on_hand] (dev table from p1_inventory_on_hand.csv) with the real Primarius source.
IF OBJECT_ID(N'mcp.inventory', N'V') IS NULL
    EXEC (N'CREATE VIEW mcp.inventory AS SELECT 1 AS placeholder');
GO
ALTER VIEW mcp.inventory AS
SELECT
    [pallet_id],
    [item_code],
    [item_description],
    [category],
    [storage],
    [received_date],
    [date_on_label],
    [est_days_left],
    [cases_on_hand],
    [lbs],
    [location],
    [posted_to_portal],
    [cases_on_open_orders]
FROM dbo.[p1_inventory_on_hand];
GO

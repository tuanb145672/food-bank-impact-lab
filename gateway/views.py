"""The curated `mcp.*` views: the only things the gateway can read.

One definition drives both the demo SQLite database and the checks in tests, so the
dev views match sql/01_create_mcp_schema_and_views.sql. Private data never appears
here: no partner phone numbers or private addresses, nothing about neighbors/clients,
no donor names or contact details.
"""

from __future__ import annotations

# view name -> (source table / CSV name, columns exposed, description for Claude)
VIEWS: dict[str, tuple[str, list[str], str]] = {
    "available_food": (
        "p3_available_food_list",
        ["item_code", "description", "category", "storage", "packing", "unit",
         "weight_per_case_lb", "cases_available", "no_cost_to_partner", "limit_per_agency_cases"],
        "What partners can order on the portal right now (Available Food List).",
    ),
    "orders": (
        "p3_orders",
        ["order_no", "partner_id", "placed_at", "requested_date", "delivery_or_pickup",
         "time_partner_chose", "status", "comment_box", "lines", "total_cases_ordered", "approx_lbs_ordered"],
        "Portal orders, one row per order. comment_box is free text typed by partners.",
    ),
    "order_lines": (
        "p3_order_lines",
        ["order_no", "item_code", "description", "storage", "cases_ordered", "cases_released",
         "cases_picked", "line_result", "removal_reason"],
        "Every line on every order and what happened to it (ok, reduced, removed, short at pick, added from comment).",
    ),
    "delivery_sheets": (
        "p3_delivery_sheets",
        ["date", "driver", "stop_type", "who", "order_no", "time_partner_chose", "window_given",
         "pallets_dry", "pallets_refrigerated", "pallets_frozen", "handwritten_note"],
        "Printed delivery sheets: the time the partner chose vs the two-hour window the driver works to.",
    ),
    "partners": (
        "shared_partners",
        ["partner_id", "label", "type", "zip", "town", "orders_placed_by", "gets_food_by",
         "usual_order_days", "distribution_days", "families_per_week", "has_cooler", "has_freezer",
         "cold_storage_pallets", "dry_storage_pallets"],
        "Partner agencies by ID. No phone numbers or private addresses.",
    ),
    "distribution_calendar": (
        "shared_distribution_calendar",
        ["date", "weekday", "partner_id", "distribution_type", "zip", "start_time", "food_drop_time",
         "expected_households", "pallets_planned", "cancelled", "cancel_reason"],
        "Partner distribution schedule.",
    ),
    "inventory": (
        "p1_inventory_on_hand",
        ["pallet_id", "item_code", "item_description", "category", "storage", "received_date",
         "date_on_label", "est_days_left", "cases_on_hand", "lbs", "location", "posted_to_portal",
         "cases_on_open_orders"],
        "Pallets in the warehouse with storage, location and estimated days left.",
    ),
}

VIEW_NAMES = set(VIEWS)

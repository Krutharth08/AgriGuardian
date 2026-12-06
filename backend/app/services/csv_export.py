"""Mission-log CSV export for regulatory reporting (spec §E.7, §I.6).

The exact CIB&RC reporting format is an open question (spec §J.1); this is the
default column set. Every cell is quoted; cells starting with = + - @ TAB CR are
prefixed with ' (formula-injection guard); output is UTF-8 with a BOM for Excel.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime
from zoneinfo import ZoneInfo

CSV_COLUMNS = [
    "log_id", "order_id", "is_simulation", "outcome", "date_ist", "start_time_ist", "end_time_ist", "state", "district",
    "village", "field_lat", "field_lon", "crop", "target_condition", "product_name", "active_ingredient", "formulation",
    "cib_rc_registration_no", "batch_number", "product_quantity_used", "product_quantity_unit", "spray_volume_l",
    "area_sprayed_ha", "drone_uin", "drone_make_model", "operator_name", "rpc_number", "store_name",
    "store_licence_number", "wind_kmh", "gust_kmh", "temp_c", "preflight_id", "reported_at", "notes",
]
IST = ZoneInfo("Asia/Kolkata")
DANGEROUS_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def escape_cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        text = "true" if value else "false"
    elif isinstance(value, datetime):
        text = value.isoformat()
    else:
        text = str(value)
    if text.startswith(DANGEROUS_PREFIXES):
        return "'" + text
    return text


def ist(value: datetime | None, fmt: str) -> str | None:
    if value is None:
        return None
    return value.astimezone(IST).strftime(fmt)


def render(rows: list[dict]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    for row in rows:
        writer.writerow([escape_cell(row.get(column)) for column in CSV_COLUMNS])
    return "﻿" + buffer.getvalue()

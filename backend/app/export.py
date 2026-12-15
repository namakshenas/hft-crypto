"""Excel (.xlsx) export of the paper fills. Numbers stay numbers (Decimal in, numeric cells out),
so they can be summed and filtered in Excel; only the formatting adds thousands separators."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
from typing import Iterable

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

MAX_OFFSET_MINUTES = 14 * 60
TOMAN = "#,##0"
SIGNED_TOMAN = "+#,##0;[Red]-#,##0;0"
# Other currencies (USDT): amounts keep three decimals, prices up to eight.
MONEY = "#,##0.000"
SIGNED_MONEY = "+#,##0.000;[Red]-#,##0.000;0"


def clamp_offset(minutes: int) -> int:
    """The viewer's UTC offset in minutes (Tehran: +210), limited to real time zones."""
    return max(-MAX_OFFSET_MINUTES, min(MAX_OFFSET_MINUTES, int(minutes)))


def offset_label(minutes: int) -> str:
    sign = "+" if minutes >= 0 else "-"
    h, m = divmod(abs(minutes), 60)
    return f"UTC{sign}{h:02d}:{m:02d}"


def _local(ts: datetime, minutes: int) -> datetime:
    """Excel has no time zones: the wall-clock time at the viewer's offset, without tzinfo."""
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return (ts.astimezone(timezone.utc) + timedelta(minutes=minutes)).replace(tzinfo=None)


def _price_format(p: Decimal, most: int = 2) -> str:
    """Keep the decimals a price really has (up to `most`): Nobitex moves in 0.1 Toman."""
    exp = -p.normalize().as_tuple().exponent
    return TOMAN if exp <= 0 else TOMAN + "." + "0" * min(exp, most)


def fills_filename(now: datetime, minutes: int, simulation: str = "tmn") -> str:
    """The first simulation keeps the old name; the others carry theirs (fills-usdt-…)."""
    tag = "" if simulation == "tmn" else f"{simulation}-"
    return f"fills-{tag}{_local(now, minutes):%Y-%m-%d-%H%M}.xlsx"


def fills_xlsx(rows: Iterable[dict], tz_offset_minutes: int = 0, ccy: str = "TMN") -> bytes:
    """One sheet, "Fills": every fill, newest first, with the same columns as the Fills table.
    `ccy`: the simulation's currency (titles and number formats; Toman is whole numbers)."""
    minutes = clamp_offset(tz_offset_minutes)
    toman = ccy == "TMN"
    money, signed = (TOMAN, SIGNED_TOMAN) if toman else (MONEY, SIGNED_MONEY)
    wb = Workbook()
    ws = wb.active
    ws.title = "Fills"
    headers = [
        ("#", 8, None),
        (f"Time ({offset_label(minutes)})", 20, "yyyy-mm-dd hh:mm:ss"),
        ("Exchange", 11, None),
        ("Coin", 8, None),
        ("Side", 7, None),
        (f"Price ({ccy})", 17, None),       # per row: keeps the price's own decimals
        ("Quantity", 16, "General"),
        ("Toman" if toman else ccy, 15, money),
        (f"Fee ({ccy})", 12, money),
        ("Liquidity", 10, None),
        ("Reason", 11, None),
        (f"Realized PnL ({ccy})", 18, signed),
        ("Coin held after (qty)", 20, "General"),
        (f"Coin held after, cost ({ccy})", 25, money),
    ]
    ws.append([h for h, _, _ in headers])
    head_fill = PatternFill("solid", fgColor="F1F5F9")
    for i, (_, width, _) in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=i)
        cell.font = Font(bold=True)
        cell.fill = head_fill
        cell.alignment = Alignment(horizontal="left" if i <= 5 or i in (10, 11) else "right")
        ws.column_dimensions[get_column_letter(i)].width = width

    ordered = sorted(rows, key=lambda r: (r.get("id") or 0, r["ts"]), reverse=True)
    for r in ordered:
        sell = r["side"] == "sell"
        ws.append([
            r.get("id"),
            _local(r["ts"], minutes),
            str(r["exchange"]).title(),
            r["symbol"],
            r["side"],
            r["price"],
            r["qty"],
            r["notional_tmn"],
            r["fee_tmn"],
            r["liquidity"],
            r["reason"].replace("_", " "),
            r["realized_tmn"] if sell else None,      # buys realize nothing (shown as — on the page)
            r["inv_qty_after"],
            r["inv_cost_after"],
        ])
        row = ws.max_row
        for i, (_, _, fmt) in enumerate(headers, start=1):
            if fmt:
                ws.cell(row=row, column=i).number_format = fmt
        ws.cell(row=row, column=6).number_format = _price_format(Decimal(r["price"]), 2 if toman else 8)

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(ws.max_row, 1)}"
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()

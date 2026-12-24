from datetime import datetime, timezone
from decimal import Decimal as D
from io import BytesIO

from openpyxl import load_workbook

from app.export import clamp_offset, fills_filename, fills_xlsx, offset_label

T = datetime(2026, 12, 8, 10, 0, 0, tzinfo=timezone.utc)


def fill(id_, side, price, qty, realized, ts=T, exchange="nobitex"):
    return {"id": id_, "ts": ts, "exchange": exchange, "symbol": "DOGE", "side": side, "price": D(price),
            "qty": D(qty), "notional_tmn": D(price) * D(qty), "fee_tmn": D("10000"), "liquidity": "maker",
            "reason": "quote", "realized_tmn": D(realized), "inv_qty_after": D("0"), "inv_cost_after": D("0")}


def test_fills_sheet_has_every_fill_newest_first_as_numbers():
    rows = [fill(1, "buy", "14893.9", "335.71", "0"),
            fill(2, "sell", "14953.5", "335.71", "-1234.5"),
            {**fill(3, "sell", "100499", "50", "9870"), "reason": "stop_loss", "liquidity": "taker",
             "exchange": "wallex"}]
    ws = load_workbook(BytesIO(fills_xlsx(rows, 210)))["Fills"]
    assert ws["B1"].value == "Time (UTC+03:30)"
    assert [ws.cell(r, 1).value for r in (2, 3, 4)] == [3, 2, 1]            # newest first
    assert ws["B4"].value == datetime(2026, 12, 8, 13, 30)                 # Tehran wall clock
    assert ws["C2"].value == "Wallex" and ws["K2"].value == "stop loss" and ws["J2"].value == "taker"
    assert ws["F4"].value == 14893.9 and ws["F4"].number_format == "#,##0.0"   # a price keeps its own decimals
    assert ws["F2"].number_format == "#,##0" and ws["F1"].value == "Price (USDT)" and ws["H1"].value == "USDT"
    assert ws["L4"].value is None                                          # a buy realizes nothing
    assert ws["L3"].value == -1234.5 and ws["H2"].number_format == "#,##0.000"
    assert ws.freeze_panes == "A2" and ws.auto_filter.ref == "A1:N4"


def test_empty_export_and_offsets():
    ws = load_workbook(BytesIO(fills_xlsx([], 0)))["Fills"]
    assert ws.max_row == 1 and ws["A1"].value == "#"
    assert clamp_offset(99999) == 840 and offset_label(-300) == "UTC-05:00"
    assert fills_filename(T, 210) == "fills-2026-12-08-1330.xlsx"

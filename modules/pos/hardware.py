"""Provider-neutral ESC/POS command generation for local POS bridges."""

from decimal import Decimal


ESC = b"\x1b"
GS = b"\x1d"


def _text(value):
    return str(value or "").encode("cp437", errors="replace")


def open_cash_drawer_command():
    return ESC + b"p\x00\x19\xfa"


def customer_display_command(line_one="", line_two=""):
    # Most USB/serial customer displays accept plain text; the local bridge can
    # translate this payload for a vendor-specific display protocol.
    return _text(f"{str(line_one)[:20]:<20}{str(line_two)[:20]:<20}")


def receipt_command(*, company_name, order_number, lines, total, footer="Thank you"):
    chunks = [ESC + b"@", ESC + b"a\x01", _text(company_name) + b"\n", _text(order_number) + b"\n", ESC + b"a\x00"]
    for line in lines:
        quantity = Decimal(str(line.get("quantity", 0)))
        amount = Decimal(str(line.get("amount", 0)))
        chunks.append(_text(f"{line.get('name', '')[:24]} x{quantity:g} {amount:,.2f}") + b"\n")
    chunks.extend([b"------------------------------\n", _text(f"TOTAL {Decimal(str(total)):,.2f}") + b"\n", _text(footer) + b"\n\n\n", GS + b"V\x00"])
    return b"".join(chunks)

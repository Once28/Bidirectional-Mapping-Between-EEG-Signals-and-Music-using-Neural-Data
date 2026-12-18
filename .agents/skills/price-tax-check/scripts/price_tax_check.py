#!/usr/bin/env python3
"""Check exported store orders by arithmetic: line prices and discounts, subtotal, order discount, shipping, tax,
rounding and the order total, against the rates and rules you state. Read-only; it writes nothing.

  price_tax_check.py orders.csv --rules rules.json        one row per order line, order columns repeated
  price_tax_check.py orders.json --rules rules.json       a list of orders, each with a "lines" list
  price_tax_check.py orders/ --rules rules.json           a folder of .json files, one order or a list per file
  price_tax_check.py orders.csv --map order_id="Order #" --map total="Grand Total"

What it checks, per order:
  lines      qty x unit price - line discount = line total; a line discount is not negative and not more
             than the line
  subtotal   the sum of the line totals = the stated subtotal
  discount   the order discount is not more than the subtotal; a discount code is in the rules, its amount
             (percent or fixed) is right, and the subtotal reaches its minimum
  shipping   the charge = the method's price in the rules, or 0 when the subtotal reaches its free_over
             amount (at or above; on the subtotal after the order discount unless the rules say before)
  tax        each line at its rate (a tax_rate column, or a tax_class looked up in the rules, a region's rate
             first), the order discount spread over the lines by their share when discount_before_tax,
             shipping at the shipping class rate when tax_on_shipping; prices before tax or including tax;
             the sum = the stated tax, rounded per line or once on the order as the rules say
  total      subtotal - order discount + shipping (+ tax when prices are before tax) = the stated total
             (compared exactly when tax_rounding is line or order, since one cent is the difference)
  rounding   no amount has more decimals than its currency uses; one currency per order; no negative total

Rules file (JSON, see references/rules-example.json). Each key holds a value, or {"value": ..., "source": ...}:
  prices_include_tax (false), tax_rounding (line | order | either; default either), rounding_method
  (half_up | half_even), discount_before_tax (true), tax_on_shipping (false), shipping_tax_class,
  tax_rates {class: percent}, region_tax_rates {region: {class: percent}}, free_shipping_basis
  (after_order_discount | before_order_discount), shipping {METHOD: {price, free_over}},
  discount_codes {CODE: {percent | amount, min_subtotal, max_amount}}.
Without --rules, only the rates written on each line are used; shipping above 0 and order discounts are then
not verified, because there is no rule to check them against.

It checks the maths against the rates and rules you give. It does not know whether a rate is the legally right
one for a product or a place. Not tax or legal advice.

Canonical columns: order_id currency region sku qty unit_price line_discount line_total tax_class tax_rate
line_tax subtotal discount_code order_discount shipping_method shipping shipping_tax tax_total total.

Exit codes: 0 = pass, 1 = fail (a wrong line, subtotal, discount, shipping, tax or total, tax rounded the wrong
            way, too many decimals, mixed currencies, a negative total),
            2 = not verified (a tax class with no rate, a code or shipping method not in the rules, an
                unreadable amount) or blocked (no orders, columns it cannot map, an unreadable rules file).
            The last line printed is the result.
"""
import argparse
import csv
import json
import pathlib
import re
import sys
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, ROUND_HALF_EVEN

HERE = pathlib.Path(__file__).resolve().parent
CURRENCY_FILE = HERE.parent / "references" / "currency-decimals.json"

ALIASES = {
    "order_id": ["order_id", "order", "order_number", "order_no", "order_name", "orderid", "name", "id"],
    "currency": ["currency", "ccy", "currency_code"],
    "region": ["region", "tax_region", "state", "province", "ship_region", "country"],
    "sku": ["sku", "lineitem_sku", "product_sku", "item"],
    "qty": ["qty", "quantity", "lineitem_quantity", "units"],
    "unit_price": ["unit_price", "price", "lineitem_price", "item_price", "price_each"],
    "line_discount": ["line_discount", "lineitem_discount", "item_discount"],
    "line_total": ["line_total", "line_amount", "line_subtotal", "item_total"],
    "tax_class": ["tax_class", "tax_category", "tax_code"],
    "tax_rate": ["tax_rate", "tax_percent", "tax_pct", "vat_rate", "gst_rate"],
    "line_tax": ["line_tax", "item_tax", "lineitem_tax"],
    "subtotal": ["subtotal", "sub_total", "items_total"],
    "discount_code": ["discount_code", "coupon", "coupon_code", "promo_code"],
    "order_discount": ["order_discount", "discount", "discount_amount", "discount_total", "cart_discount"],
    "shipping_method": ["shipping_method", "shipping_service", "delivery_method"],
    "shipping": ["shipping", "shipping_price", "shipping_amount", "shipping_total", "delivery"],
    "shipping_tax": ["shipping_tax"],
    "tax_total": ["tax_total", "taxes", "tax", "total_tax", "vat", "gst"],
    "total": ["total", "grand_total", "order_total"],
}
LINE_FIELDS = ["sku", "qty", "unit_price", "line_discount", "line_total", "tax_class", "tax_rate", "line_tax"]
ORDER_MONEY = ["subtotal", "order_discount", "shipping", "shipping_tax", "tax_total", "total"]


def norm(name):
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def money(text):
    """Decimal, None if empty, ValueError if unreadable. Accepts 1,234.50 and (5.00) and a leading symbol."""
    if text is None:
        return None
    s = str(text).strip()
    if s == "":
        return None
    s = re.sub(r"^[^\d\-\(\.]+", "", s).replace(",", "").replace(" ", "")
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    try:
        value = Decimal(s)
    except InvalidOperation:
        raise ValueError(text)
    if not value.is_finite():
        raise ValueError(text)
    return -value if neg else value


def percent(text):
    if text is None or str(text).strip() == "":
        return None
    try:
        value = Decimal(str(text).strip().rstrip("%").strip())
    except InvalidOperation:
        raise ValueError(text)
    if not value.is_finite():
        raise ValueError(text)
    return value


def unwrap(v):
    return v.get("value") if isinstance(v, dict) and "value" in v else v


class Order:
    def __init__(self, oid, source):
        self.oid, self.source = oid, source
        self.fields, self.lines, self.notes, self.currencies = {}, [], [], set()


def map_headers(headers, mapping):
    found, normed = {}, {norm(h): h for h in headers}
    for canon, actual in mapping.items():
        if actual in headers:
            found[canon] = actual
        elif norm(actual) in normed:
            found[canon] = normed[norm(actual)]
    for canon, names in ALIASES.items():
        if canon in found:
            continue
        for n in names:
            if n in normed and normed[n] not in found.values():
                found[canon] = normed[n]
                break
    return found


def read_csv(path, mapping):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        rows = list(reader)
    cols = map_headers(headers, mapping)
    orders, order = {}, []
    if "order_id" not in cols:
        return [], headers, cols
    for i, row in enumerate(rows, 2):
        get = lambda c: (row.get(cols[c]) or "").strip() if c in cols else None
        oid = get("order_id")
        if not oid:
            continue
        if oid not in orders:
            o = Order(oid, f"{path.name} row {i}")
            for c in ALIASES:
                if c not in LINE_FIELDS:
                    o.fields[c] = get(c)
            orders[oid] = o
            order.append(oid)
        o = orders[oid]
        if get("currency"):
            o.currencies.add(get("currency").upper())
        for c in ORDER_MONEY + ["discount_code", "shipping_method", "region"]:
            v = get(c)
            if v and o.fields.get(c) and v != o.fields[c]:
                o.notes.append(f"rows disagree on {c} ({o.fields[c]} vs {v} at row {i}); the first was used")
            elif v and not o.fields.get(c):
                o.fields[c] = v
        o.lines.append({c: get(c) for c in LINE_FIELDS} | {"_where": f"row {i}"})
    return [orders[k] for k in order], headers, cols


def order_from_json(item, mapping, source):
    cols = map_headers(list(item.keys()), mapping)
    oid = str(item.get(cols["order_id"], "")).strip() if "order_id" in cols else ""
    if not oid:
        return None, set(item.keys())
    o = Order(oid, source)
    for c in ALIASES:
        if c not in LINE_FIELDS and c in cols:
            v = item.get(cols[c])
            o.fields[c] = None if v is None else str(v).strip()
    if o.fields.get("currency"):
        o.currencies.add(o.fields["currency"].upper())
    lines = item.get("lines") or item.get("line_items") or item.get("items") or []
    for n, line in enumerate(lines, 1):
        if not isinstance(line, dict):
            continue
        lc = map_headers(list(line.keys()), mapping)
        rec = {c: (None if line.get(lc[c]) is None else str(line.get(lc[c])).strip()) if c in lc else None
               for c in LINE_FIELDS}
        if line.get("currency"):
            o.currencies.add(str(line["currency"]).strip().upper())
        o.lines.append(rec | {"_where": f"line {n}"})
    return o, set(item.keys())


def read_json(src, mapping):
    files = sorted(src.glob("*.json")) if src.is_dir() else [src]
    orders, seen, bad = [], set(), []
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            bad.append(f"{f.name}: {exc}")
            continue
        if isinstance(data, dict) and isinstance(data.get("orders"), list):
            data = data["orders"]
        items = data if isinstance(data, list) else [data]
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                bad.append(f"{f.name}: item {idx} is not an object")
                continue
            o, keys = order_from_json(item, mapping, f.name + (f" item {idx}" if len(items) > 1 else ""))
            seen |= keys
            if o is None:
                bad.append(f"{f.name}: order without an id (item {idx})")
            else:
                orders.append(o)
    return orders, sorted(seen), bad


def flag(v, default, name):
    """A yes/no rule: true/false, or the words true/false/yes/no/1/0. Anything else is an error, not a guess."""
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and v in (0, 1):
        return bool(v)
    t = str(v).strip().lower()
    if t in ("true", "yes", "1"):
        return True
    if t in ("false", "no", "0"):
        return False
    raise ValueError(f"{name} is {v!r}; use true or false")


def load_rules(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("the rules file is not a JSON object")
    r = {k: unwrap(v) for k, v in data.items()}
    out = {
        "include": flag(r.get("prices_include_tax"), False, "prices_include_tax"),
        "rounding": str(r.get("tax_rounding") or "either").lower(),
        "method": str(r.get("rounding_method") or "half_up").lower(),
        "before_tax": flag(r.get("discount_before_tax"), True, "discount_before_tax"),
        "tax_ship": flag(r.get("tax_on_shipping"), False, "tax_on_shipping"),
        "ship_class": (str(r["shipping_tax_class"]).strip().lower() if r.get("shipping_tax_class") else None),
        "rates": {str(k).strip().lower(): percent(unwrap(v)) for k, v in (r.get("tax_rates") or {}).items()},
        "regions": {str(reg).strip().upper(): {str(k).strip().lower(): percent(unwrap(v)) for k, v in t.items()}
                    for reg, t in (r.get("region_tax_rates") or {}).items()},
        "basis": str(r.get("free_shipping_basis") or "after_order_discount").lower(),
        "shipping": {str(k).strip().upper(): v for k, v in (r.get("shipping") or {}).items()},
        "codes": {str(k).strip().upper(): v for k, v in (r.get("discount_codes") or {}).items()},
        "has_shipping": "shipping" in r, "has_codes": "discount_codes" in r,
    }
    if out["rounding"] not in ("line", "order", "either"):
        raise ValueError(f"tax_rounding is {out['rounding']!r}; use line, order or either")
    if out["method"] not in ("half_up", "half_even"):
        raise ValueError(f"rounding_method is {out['method']!r}; use half_up or half_even")
    if out["basis"] not in ("after_order_discount", "before_order_discount"):
        raise ValueError(f"free_shipping_basis is {out['basis']!r}")
    return out


DEFAULT_RULES = {"include": False, "rounding": "either", "method": "half_up", "before_tax": True, "tax_ship": False,
                 "ship_class": None, "rates": {}, "regions": {}, "basis": "after_order_discount", "shipping": {},
                 "codes": {}, "has_shipping": False, "has_codes": False}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source", help="a CSV of order lines, a JSON file of orders, or a folder of .json orders")
    p.add_argument("--rules", help="JSON file of tax rates, rounding, shipping and discount rules")
    p.add_argument("--map", action="append", default=[], metavar="CANON=HEADER", help="name a column (repeatable)")
    p.add_argument("--prices-include-tax", action="store_true", help="prices include tax (overrides the rules file)")
    p.add_argument("--decimals", type=int, help="decimals for every currency (default: references/currency-decimals.json, else 2)")
    p.add_argument("--tolerance", help="largest difference accepted as rounding (default one unit of the last decimal)")
    args = p.parse_args()

    src = pathlib.Path(args.source)
    if not src.exists():
        print(f"blocked: {src} does not exist")
        return 2
    mapping = {}
    for m in args.map:
        if "=" not in m:
            print(f"blocked: --map {m!r} is not CANON=HEADER")
            return 2
        k, v = (x.strip() for x in m.split("=", 1))
        if k not in ALIASES:
            print(f"blocked: --map {k!r} is not a canonical name; use one of: {', '.join(ALIASES)}")
            return 2
        mapping[k] = v
    rules = dict(DEFAULT_RULES)
    if args.rules:
        try:
            rules = load_rules(args.rules)
        except (OSError, ValueError, AttributeError, TypeError) as exc:
            print(f"blocked: cannot read the rules file {args.rules}: {exc}")
            return 2
    if args.prices_include_tax:
        rules["include"] = True
    try:
        cur_table = {k.upper(): int(unwrap(v)) for k, v in
                     json.loads(CURRENCY_FILE.read_text(encoding="utf-8"))["currencies"].items()}
    except (OSError, ValueError, KeyError, TypeError):
        cur_table = {}
    try:
        tol_arg = Decimal(args.tolerance) if args.tolerance else None
    except InvalidOperation:
        print(f"blocked: --tolerance {args.tolerance!r} is not a number")
        return 2
    rmode = ROUND_HALF_EVEN if rules["method"] == "half_even" else ROUND_HALF_UP

    read_problems = []
    if src.is_dir() or src.suffix.lower() == ".json":
        orders, headers, read_problems = read_json(src, mapping)
        cols_seen = set()
        for o in orders:
            cols_seen |= {k for k, v in o.fields.items() if v is not None}
            for ln in o.lines:
                cols_seen |= {k for k, v in ln.items() if v is not None and k != "_where"}
    else:
        try:
            orders, headers, cols = read_csv(src, mapping)
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            print(f"blocked: cannot read {src}: {exc}")
            return 2
        cols_seen = set(cols)
        if "order_id" not in cols:
            print(f"columns seen: {', '.join(headers) or '(none)'}")
            print("blocked: no order id column found; name it with --map order_id=<header>")
            return 2
    if not orders:
        for r in read_problems:
            print(f"could not read: {r}")
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print(f"blocked: no orders found in {src}")
        return 2
    if not cols_seen & {"line_total", "unit_price", "total"}:
        print(f"columns seen: {', '.join(headers) or '(none)'}")
        print("blocked: no amount columns found (line total, unit price or total); name them with --map")
        return 2

    print(f"price and tax check: {len(orders)} orders from {src}")
    print(f"rules: {args.rules or 'none (only the rate written on each line)'}; prices "
          f"{'include' if rules['include'] else 'exclude'} tax; tax rounding {rules['rounding']} "
          f"({rules['method']}); order discount {'before' if rules['before_tax'] else 'after'} tax; "
          f"shipping {'taxed' if rules['tax_ship'] else 'not taxed'}")
    if args.rules:
        print("note: the rules file values are yours; the script does not check them against any law")
    fails, unverified, warns, info = [], [], [], []
    for r in read_problems:
        unverified.append(f"could not read {r}")

    clean = 0
    for o in orders:
        f, tag, bad, nv = o.fields, o.oid, [], []
        for note in o.notes:
            warns.append(f"{tag}: {note}")
        cur = (f.get("currency") or "").upper()
        if len(o.currencies) > 1:
            bad.append(f"more than one currency: {', '.join(sorted(o.currencies))}")
        if args.decimals is not None:
            dec = args.decimals
        elif cur in cur_table:
            dec = cur_table[cur]
        else:
            dec = 2
            if cur:
                warns.append(f"{tag}: currency {cur} is not in references/currency-decimals.json; 2 decimals assumed")
        unit = Decimal(1).scaleb(-dec)
        tol = tol_arg if tol_arg is not None else unit
        q = lambda d: d.quantize(unit, rounding=rmode)

        def too_fine(label, value, warn_only=False):
            if value is not None and value != value.quantize(unit, rounding=rmode):
                msg = f"{label} {value} has more decimals than {cur or 'the currency'} uses ({dec})"
                (warns.append(f"{tag}: {msg}") if warn_only else bad.append(msg))

        if not o.lines:
            nv.append("no order lines")
        region = (f.get("region") or "").strip().upper()
        bases, line_ok = [], True
        subtotal_sum = Decimal(0)
        for ln in o.lines:
            where = ln["_where"]
            try:
                qty, price, ldisc, stated = (money(ln.get(c)) for c in ("qty", "unit_price", "line_discount", "line_total"))
            except ValueError as exc:
                nv.append(f"{where}: unreadable amount {exc}")
                line_ok = False
                continue
            too_fine(f"{where}: unit price", price, warn_only=True)
            for lab, val in (("line discount", ldisc), ("line total", stated)):
                too_fine(f"{where}: {lab}", val)
            ldisc = ldisc or Decimal(0)
            if ldisc < 0:
                bad.append(f"{where}: line discount {ldisc} is negative")
            if qty is not None and price is not None:
                gross = q(qty * price)
                if ldisc > gross:
                    bad.append(f"{where}: line discount {ldisc} is more than the line {gross}")
                computed = gross - ldisc
                if stated is not None and abs(stated - computed) > tol:
                    bad.append(f"{where}: {qty} x {price}" + (f" - {ldisc}" if ldisc else "")
                               + f" = {computed}, but the line says {stated}")
                amount = stated if stated is not None else computed
            elif stated is not None:
                amount = stated
                nv.append(f"{where}: quantity or unit price missing, line total {stated} not checked")
            else:
                nv.append(f"{where}: no line total and no quantity x price")
                line_ok = False
                continue
            subtotal_sum += amount
            rate = None
            try:
                rate = percent(ln.get("tax_rate"))
            except ValueError as exc:
                nv.append(f"{where}: unreadable tax rate {exc}")
            cls = (ln.get("tax_class") or "").strip().lower()
            if rate is None and cls:
                if region and cls in rules["regions"].get(region, {}):
                    rate = rules["regions"][region][cls]
                elif cls in rules["rates"]:
                    rate = rules["rates"][cls]
                else:
                    nv.append(f"{where}: tax class '{cls}' has no rate"
                              + (f" for region {region}" if region else "") + f" in {args.rules or 'a rules file'}")
            elif rate is None and not cls:
                nv.append(f"{where}: no tax rate or tax class, so its tax is not checked")
            try:
                ltax = money(ln.get("line_tax"))
            except ValueError as exc:
                nv.append(f"{where}: unreadable line tax {exc}")
                ltax = None
            bases.append((where, amount, rate, ltax))

        try:
            st = {c: money(f.get(c)) for c in ORDER_MONEY}
        except ValueError as exc:
            nv.append(f"unreadable order amount {exc}")
            st = {c: None for c in ORDER_MONEY}
            line_ok = False
        for c in ORDER_MONEY:
            too_fine(c.replace("_", " "), st[c])
        if line_ok and o.lines and st["subtotal"] is not None and abs(st["subtotal"] - subtotal_sum) > tol:
            bad.append(f"subtotal says {st['subtotal']}, the lines add up to {subtotal_sum}")
        sub = st["subtotal"] if st["subtotal"] is not None else subtotal_sum

        # order discount
        disc = st["order_discount"] or Decimal(0)
        code = (f.get("discount_code") or "").strip().upper()
        if disc < 0:
            bad.append(f"order discount {disc} is negative")
        if disc > sub:
            bad.append(f"order discount {disc} is more than the subtotal {sub}")
        if code:
            rule = rules["codes"].get(code)
            if rule is None:
                nv.append(f"discount code {code} is not in {args.rules or 'a rules file'}, so its amount is not checked")
            else:
                try:
                    pct, amt = percent(rule.get("percent")), money(rule.get("amount"))
                    mins, cap = money(rule.get("min_subtotal")), money(rule.get("max_amount"))
                except (ValueError, AttributeError):
                    pct = amt = mins = cap = None
                if pct is None and amt is None:
                    nv.append(f"discount code {code} has no percent or amount in the rules")
                elif mins is not None and sub < mins and disc:
                    bad.append(f"discount code {code} needs a subtotal of {mins}, the order has {sub}, "
                               f"but {disc} was taken off")
                elif not (mins is not None and sub < mins):
                    expect = q(sub * pct / 100) if pct is not None else min(amt, sub)
                    if cap is not None:
                        expect = min(expect, cap)
                    if abs(disc - expect) > tol:
                        bad.append(f"discount code {code} gives {expect} on a subtotal of {sub}, "
                                   f"but the order took off {disc}")
        elif disc:
            nv.append(f"order discount {disc} has no discount code, so its amount is not checked")

        # shipping
        ship = st["shipping"] or Decimal(0)
        method = (f.get("shipping_method") or "").strip().upper()
        if ship < 0:
            bad.append(f"shipping {ship} is negative")
        if method and rules["has_shipping"]:
            rule = rules["shipping"].get(method)
            if rule is None:
                nv.append(f"shipping method {method} is not in the rules, so the charge {ship} is not checked")
            else:
                try:
                    price, free = money(rule.get("price")), money(rule.get("free_over"))
                except (ValueError, AttributeError):
                    price = free = None
                if price is None:
                    nv.append(f"shipping method {method} has no price in the rules")
                else:
                    basis = sub - disc if rules["basis"] == "after_order_discount" else sub
                    expect = Decimal(0) if free is not None and basis >= free else price
                    if abs(ship - expect) > tol:
                        why = (f"free at {free} or more and the order has {basis}" if expect == 0
                               else f"{method} costs {price}" + (f" below {free} (order has {basis})" if free is not None else ""))
                        bad.append(f"shipping charged {ship}, expected {expect}: {why}")
        elif ship:
            nv.append(f"shipping {ship} not checked: " + ("no shipping method on the order" if rules["has_shipping"]
                                                          else "no shipping rules given"))

        # tax
        tax_ok = line_ok and all(r is not None for _, _, r, _ in bases)
        exact, rounded_lines = Decimal(0), Decimal(0)

        def tax_on(amount, rate):
            r = rate / 100
            return amount - amount / (1 + r) if rules["include"] else amount * r

        if tax_ok:
            for where, amount, rate, ltax in bases:
                share = (disc * amount / sub) if (rules["before_tax"] and sub) else Decimal(0)
                t = tax_on(amount - share, rate)
                exact += t
                rounded_lines += q(t)
                if ltax is not None and abs(ltax - q(t)) > tol:
                    bad.append(f"{where}: tax at {rate}% on {q(amount - share)} is {q(t)}, but the line says {ltax}")
            if rules["tax_ship"] and ship:
                srate = None
                if rules["ship_class"]:
                    srate = rules["regions"].get(region, {}).get(rules["ship_class"], rules["rates"].get(rules["ship_class"]))
                if srate is None:
                    nv.append("shipping is taxed by the rules but shipping_tax_class has no rate")
                    tax_ok = False
                else:
                    t = tax_on(ship, srate)
                    exact += t
                    rounded_lines += q(t)
                    if st["shipping_tax"] is not None and abs(st["shipping_tax"] - q(t)) > tol:
                        bad.append(f"shipping tax at {srate}% on {ship} is {q(t)}, but the order says {st['shipping_tax']}")
        tax_used = st["tax_total"]
        if tax_ok and o.lines:
            by_line, by_order = q(rounded_lines), q(exact)
            if st["tax_total"] is None:
                tax_used = by_line if rules["rounding"] != "order" else by_order
                if not rules["include"]:
                    info.append(f"{tag}: no stated tax; {tax_used} used for the total check")
            else:
                # under a stated rounding rule the tax is compared exactly (or within --tolerance if given):
                # a one-cent gap is what tells per-line from per-order rounding
                ttol = tol if rules["rounding"] == "either" else (tol_arg if tol_arg is not None else Decimal(0))
                ok_line = abs(st["tax_total"] - by_line) <= ttol
                ok_order = abs(st["tax_total"] - by_order) <= ttol
                if rules["rounding"] == "line" and not ok_line:
                    bad.append(f"tax says {st['tax_total']}, rounding each line gives {by_line}"
                               + (" (that is the tax rounded once on the order; the rules say per line)" if ok_order else ""))
                elif rules["rounding"] == "order" and not ok_order:
                    bad.append(f"tax says {st['tax_total']}, rounding once on the order gives {by_order}"
                               + (" (that is the tax rounded per line; the rules say once on the order)" if ok_line else ""))
                elif rules["rounding"] == "either" and not (ok_line or ok_order):
                    bad.append(f"tax says {st['tax_total']}, the stated rates give {by_line}"
                               + (f" (or {by_order} rounded once on the order)" if by_order != by_line else ""))
                elif rules["rounding"] == "either" and by_line != by_order:
                    how = ("once on the order" if st["tax_total"] == by_order else "per line" if st["tax_total"] == by_line
                           else "within the tolerance")
                    info.append(f"{tag}: tax {st['tax_total']} matches rounding {how}")

        # total
        if st["total"] is None:
            nv.append("no stated total")
        elif rules["include"] or tax_used is not None:
            expect = sub - disc + ship + (Decimal(0) if rules["include"] else tax_used)
            if abs(st["total"] - expect) > tol:
                parts = f"subtotal {sub}" + (f" - discount {disc}" if disc else "") + (f" + shipping {ship}" if ship else "")
                parts += "" if rules["include"] else f" + tax {tax_used}"
                bad.append(f"total says {st['total']}, but {parts} = {q(expect)}")
            if st["total"] < 0:
                bad.append(f"total {st['total']} is negative")
        else:
            nv.append("total not checked: the tax could not be worked out")

        fails.extend(f"{tag}: {b}" for b in bad)
        unverified.extend(f"{tag}: {n}" for n in nv)
        if not bad and not nv:
            clean += 1

    print(f"checked and fine: {clean} of {len(orders)} orders")
    for x in fails:
        print(f"FAIL {x}")
    for x in unverified:
        print(f"NOT VERIFIED {x}")
    for x in warns:
        print(f"WARN {x}")
    for x in info:
        print(f"INFO {x}")
    print("note: the maths is checked against the stated rates and rules only; whether a rate is legally right is not checked")
    if fails:
        print(f"RESULT fail: {len(fails)} problem(s)" + (f", {len(unverified)} not verified" if unverified else ""))
        return 1
    if unverified:
        print(f"RESULT not verified: {len(unverified)} item(s) could not be checked; those orders are not a pass")
        return 2
    print(f"RESULT pass: {len(orders)} orders, lines, discounts, shipping, tax and totals agree with the rules")
    return 0


if __name__ == "__main__":
    sys.exit(main())

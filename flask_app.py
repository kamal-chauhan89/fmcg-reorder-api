"""Mock distributor API for the FMCG kirana-reorder voice agent.

Single file: paste it into PythonAnywhere's Flask quickstart app.
Built to be called by Ringg
pre-call / on-call tools. Every endpoint accepts its inputs as query
params, form fields or a JSON body, so the tool can use GET or POST.

Endpoints
  GET  /                 demo dashboard (orders, callbacks, escalations)
  GET  /health
  GET  /retailer         ?retailer_id= or ?phone=      (pre-call tool)
  GET  /catalog
  GET  /stock            ?item=noodles                  (on-call tool)
  POST /quote            retailer + items, no save      (on-call tool)
  POST /order            retailer + items, saves        (on-call tool)
  POST /callback         retailer + when + reason       (on-call tool)
  POST /escalation       retailer + type + details      (on-call tool)
  GET  /orders           JSON list
  GET  /batch.csv        Bolna batch-call CSV  ?retailer_id=R001&phone=+91...
  GET  /call-vars        one shop's call variables as JSON (single test call)
  POST /bolna-webhook    Bolna execution webhook (needs ?key= if WEBHOOK_KEY is set)
  GET  /calls            JSON list of reported calls
  POST /reset            reload seed data (needs ?key= if RESET_KEY is set)
"""


import difflib
import json
import os
import re
import sqlite3
import types
import uuid
from datetime import datetime, timedelta, timezone

from flask import Flask, g, jsonify, request


# ================================================================ demo data
# Everything here is fictional: a made-up distributor, made-up shops and generic
# product names. Edit freely, then POST /reset to reload.

DISTRIBUTOR = {
    "name": "Shree Ganesh Distributors",
    "city": "Jaipur",
    "salesman": "Ramesh",
}

# price_per_carton in INR. pcs_per_carton lets the agent accept "packets".
# aliases are what a shop owner might actually say on the phone (Hinglish).
PRODUCTS = [
    {"sku": "NDL-70", "name": "Masala instant noodles 70g", "category": "Foods",
     "pcs_per_carton": 96, "price_per_carton": 1150, "stock_cartons": 40,
     "aliases": ["noodles", "noodle", "masala noodles", "instant noodles", "maggi"],
     "substitute": "NDL-280"},
    {"sku": "NDL-280", "name": "Masala instant noodles 280g family pack", "category": "Foods",
     "pcs_per_carton": 24, "price_per_carton": 1020, "stock_cartons": 18,
     "aliases": ["family pack noodles", "bada noodles", "noodles family pack"],
     "substitute": "NDL-70"},
    {"sku": "DET-1K", "name": "Detergent powder 1kg", "category": "Home care",
     "pcs_per_carton": 20, "price_per_carton": 1480, "stock_cartons": 25,
     "aliases": ["detergent", "surf", "washing powder", "kapde ka powder", "sarf"],
     "substitute": "DET-500"},
    {"sku": "DET-500", "name": "Detergent powder 500g", "category": "Home care",
     "pcs_per_carton": 40, "price_per_carton": 1560, "stock_cartons": 12,
     "aliases": ["chhota detergent", "half kilo detergent", "500 gram surf"],
     "substitute": "DET-1K"},
    {"sku": "SOAP-4P", "name": "Bath soap 100g (pack of 4)", "category": "Personal care",
     "pcs_per_carton": 36, "price_per_carton": 2520, "stock_cartons": 0,
     "aliases": ["soap", "sabun", "nahane ka sabun", "bath soap"],
     "substitute": "SOAP-1"},
    {"sku": "SOAP-1", "name": "Bath soap 100g single", "category": "Personal care",
     "pcs_per_carton": 144, "price_per_carton": 2650, "stock_cartons": 15,
     "aliases": ["single soap", "ek wala sabun", "loose soap"],
     "substitute": None},
    {"sku": "TEA-250", "name": "Leaf tea 250g", "category": "Beverages",
     "pcs_per_carton": 48, "price_per_carton": 5280, "stock_cartons": 10,
     "aliases": ["tea", "chai", "chai patti", "chai patti 250"],
     "substitute": "TEA-100"},
    {"sku": "TEA-100", "name": "Leaf tea 100g", "category": "Beverages",
     "pcs_per_carton": 120, "price_per_carton": 5520, "stock_cartons": 8,
     "aliases": ["chhoti chai patti", "tea 100 gram"],
     "substitute": "TEA-250"},
    {"sku": "BIS-GL", "name": "Glucose biscuits 100g", "category": "Foods",
     "pcs_per_carton": 120, "price_per_carton": 1080, "stock_cartons": 60,
     "aliases": ["biscuit", "biscuits", "glucose biscuit", "parle", "biskut"],
     "substitute": None},
    {"sku": "BIS-CR", "name": "Cream biscuits 75g", "category": "Foods",
     "pcs_per_carton": 96, "price_per_carton": 1820, "stock_cartons": 22,
     "aliases": ["cream biscuit", "cream wala biscuit"],
     "substitute": "BIS-GL"},
    {"sku": "OIL-1L", "name": "Mustard oil 1L pouch", "category": "Staples",
     "pcs_per_carton": 12, "price_per_carton": 1980, "stock_cartons": 30,
     "aliases": ["oil", "tel", "sarson ka tel", "mustard oil", "kachi ghani"],
     "substitute": None},
    {"sku": "SALT-1K", "name": "Iodised salt 1kg", "category": "Staples",
     "pcs_per_carton": 25, "price_per_carton": 600, "stock_cartons": 50,
     "aliases": ["salt", "namak", "iodised salt"],
     "substitute": None},
    {"sku": "TP-150", "name": "Toothpaste 150g", "category": "Personal care",
     "pcs_per_carton": 48, "price_per_carton": 4320, "stock_cartons": 14,
     "aliases": ["toothpaste", "paste", "manjan", "colgate"],
     "substitute": None},
    {"sku": "SHMP-SC", "name": "Shampoo sachet strip (16 sachets)", "category": "Personal care",
     "pcs_per_carton": 60, "price_per_carton": 1800, "stock_cartons": 35,
     "aliases": ["shampoo", "shampoo sachet", "shampoo ki ladi", "ladi"],
     "substitute": None},
    {"sku": "DW-BAR", "name": "Dishwash bar 200g", "category": "Home care",
     "pcs_per_carton": 60, "price_per_carton": 1080, "stock_cartons": 28,
     "aliases": ["dishwash", "bartan sabun", "vim", "bartan wala bar"],
     "substitute": None},
]

# Phone numbers are placeholders. Replace one with your own number
# (international format) to test the agent on yourself.
RETAILERS = [
    {"retailer_id": "R001", "shop_name": "Sharma General Store", "owner_name": "Sharma ji",
     "phone": "+919000000001", "area": "Malviya Nagar", "beat_day": "Tuesday",
     "credit_limit": 25000, "outstanding": 6200,
     "last_order": [{"sku": "NDL-70", "qty": 2}, {"sku": "DET-1K", "qty": 1},
                    {"sku": "BIS-GL", "qty": 3}]},
    {"retailer_id": "R002", "shop_name": "Gupta Kirana", "owner_name": "Gupta ji",
     "phone": "+919000000002", "area": "Vaishali Nagar", "beat_day": "Wednesday",
     "credit_limit": 15000, "outstanding": 13800,
     "last_order": [{"sku": "SOAP-4P", "qty": 1}, {"sku": "TEA-250", "qty": 1}]},
    {"retailer_id": "R003", "shop_name": "Balaji Provision Store", "owner_name": "Mahesh bhai",
     "phone": "+919000000003", "area": "Mansarovar", "beat_day": "Thursday",
     "credit_limit": 40000, "outstanding": 0,
     "last_order": [{"sku": "OIL-1L", "qty": 4}, {"sku": "SALT-1K", "qty": 2},
                    {"sku": "TP-150", "qty": 1}]},
    {"retailer_id": "R004", "shop_name": "Jain Medical & General", "owner_name": "Jain sahab",
     "phone": "+919000000004", "area": "C-Scheme", "beat_day": "Friday",
     "credit_limit": 20000, "outstanding": 2500,
     "last_order": [{"sku": "SHMP-SC", "qty": 2}, {"sku": "TP-150", "qty": 1}]},
    {"retailer_id": "R005", "shop_name": "Raju Kirana", "owner_name": "Raju bhaiya",
     "phone": "+919000000005", "area": "Sanganer", "beat_day": "Saturday",
     "credit_limit": 10000, "outstanding": 0,
     "last_order": [{"sku": "BIS-CR", "qty": 1}, {"sku": "DW-BAR", "qty": 1}]},
]

# One live scheme the agent pitches once per call.
SCHEME = {
    "id": "SCH-DEC",
    "text": "Detergent 1kg ki 5 carton par 1 carton dishwash bar free",
    "trigger_sku": "DET-1K",
    "min_qty": 5,
    "free_sku": "DW-BAR",
    "free_qty": 1,
}

seed = types.SimpleNamespace(DISTRIBUTOR=DISTRIBUTOR, PRODUCTS=PRODUCTS,
                             RETAILERS=RETAILERS, SCHEME=SCHEME)


app = Flask(__name__)
try:  # Flask >= 2.2
    app.json.ensure_ascii = False
    app.json.sort_keys = False
except AttributeError:  # older Flask on some PythonAnywhere images
    app.config["JSON_AS_ASCII"] = False
    app.config["JSON_SORT_KEYS"] = False

DB_PATH = os.environ.get(
    "FMCG_DB_PATH", os.path.join(os.path.dirname(os.path.abspath(__file__)), "fmcg_demo.db")
)
IST = timezone(timedelta(hours=5, minutes=30))

CARTON_WORDS = {"carton", "cartons", "peti", "petti", "box", "boxes", "dabba", "case", "cases", "ctn"}
PIECE_WORDS = {"packet", "packets", "piece", "pieces", "pcs", "pc", "pack", "packs", "unit", "units"}
DOZEN_WORDS = {"dozen", "darjan", "dazan"}

HINDI_NUMBERS = {
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5,
    "chhe": 6, "che": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "dedh": 1.5, "dhai": 2.5,
}


# ---------------------------------------------------------------- storage

def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_db(force=False):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    if force:
        cur.executescript(
            "DROP TABLE IF EXISTS products; DROP TABLE IF EXISTS retailers;"
            "DROP TABLE IF EXISTS orders; DROP TABLE IF EXISTS events; DROP TABLE IF EXISTS calls;"
        )
    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS products (sku TEXT PRIMARY KEY, doc TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS retailers (retailer_id TEXT PRIMARY KEY, phone TEXT, doc TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS orders (
            order_id TEXT PRIMARY KEY, retailer_id TEXT, created_at TEXT, status TEXT,
            total REAL, doc TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events (
            event_id TEXT PRIMARY KEY, retailer_id TEXT, kind TEXT, created_at TEXT, doc TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS calls (
            execution_id TEXT PRIMARY KEY, retailer_id TEXT, status TEXT, updated_at TEXT,
            doc TEXT NOT NULL);
        """
    )
    if cur.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 0:
        for p in seed.PRODUCTS:
            cur.execute("INSERT INTO products VALUES (?, ?)", (p["sku"], json.dumps(p)))
        for r in seed.RETAILERS:
            cur.execute("INSERT INTO retailers VALUES (?, ?, ?)",
                        (r["retailer_id"], _digits(r["phone"]), json.dumps(r)))
    conn.commit()
    conn.close()


def products():
    rows = db().execute("SELECT doc FROM products").fetchall()
    return {p["sku"]: p for p in (json.loads(r["doc"]) for r in rows)}


def save_product(p):
    db().execute("UPDATE products SET doc = ? WHERE sku = ?", (json.dumps(p), p["sku"]))


def save_retailer(r):
    db().execute("UPDATE retailers SET doc = ? WHERE retailer_id = ?", (json.dumps(r), r["retailer_id"]))


# ---------------------------------------------------------------- helpers

def _digits(s):
    return re.sub(r"\D", "", str(s or ""))[-10:]


def now_ist():
    return datetime.now(IST)


def params():
    """Merge query string, form and JSON body into one dict."""
    out = dict(request.args.items())
    out.update(request.form.items())
    body = request.get_json(silent=True)
    if isinstance(body, dict):
        out.update(body)
    return out


def err(msg, status=400, **extra):
    return jsonify({"ok": False, "error": msg, **extra}), status


def rupees(x):
    x = round(x)
    s = str(abs(x))
    if len(s) > 3:  # Indian grouping: 1,23,456
        head, tail = s[:-3], s[-3:]
        head = ",".join(re.findall(r"\d{1,2}", head[::-1]))[::-1] if head else ""
        s = f"{head},{tail}"
    return f"₹{'-' if x < 0 else ''}{s}"


def find_retailer(p):
    rid = (p.get("retailer_id") or "").strip()
    phone = _digits(p.get("phone") or p.get("callee_number") or p.get("mobile"))
    if rid:
        row = db().execute("SELECT doc FROM retailers WHERE retailer_id = ?", (rid.upper(),)).fetchone()
    elif phone:
        row = db().execute("SELECT doc FROM retailers WHERE phone = ?", (phone,)).fetchone()
    else:
        return None
    return json.loads(row["doc"]) if row else None


def next_delivery_day():
    d = now_ist() + timedelta(days=1)
    if d.weekday() == 6:  # no Sunday deliveries
        d += timedelta(days=1)
    return d.strftime("%A, %d %b")


def match_products(query, catalog, limit=3):
    """Fuzzy-match spoken item names to SKUs. Returns [(score, product)]."""
    q = re.sub(r"[^a-z0-9 ]", " ", str(query).lower()).strip()
    if not q:
        return []
    if q.upper().replace(" ", "-") in catalog:
        return [(1.0, catalog[q.upper().replace(" ", "-")])]
    q_tokens = q.split()
    scored = []
    for p in catalog.values():
        names = [p["name"].lower(), p["sku"].lower()] + [a.lower() for a in p["aliases"]]
        names = [re.sub(r"[^a-z0-9 ]", " ", n).strip() for n in names]
        all_tokens = {t for n in names for t in n.split()}
        # share of spoken words found anywhere in this product's names ("500" counts for "500g")
        covered = sum(1 for t in q_tokens if any(nt.startswith(t) for nt in all_tokens))
        best = covered / len(q_tokens) * 0.95
        for n in names:
            if q == n:
                best = 1.0
                break
            ratio = difflib.SequenceMatcher(None, q, n).ratio()
            if n in q:  # a known name inside a longer phrase: weight by how much it explains
                contains = 0.8 * (0.5 + 0.5 * len(n) / len(q))
            elif len(q) > 3 and q in n:
                contains = 0.8
            else:
                contains = 0.0
            best = max(best, ratio, contains)
        if best >= 0.6:
            scored.append((round(best, 2), p))
    scored.sort(key=lambda t: -t[0])
    return scored[:limit]


def product_view(p, catalog):
    v = {
        "sku": p["sku"],
        "name": p["name"],
        "price_per_carton": p["price_per_carton"],
        "price_per_piece": round(p["price_per_carton"] / p["pcs_per_carton"], 2),
        "pcs_per_carton": p["pcs_per_carton"],
        "in_stock": p["stock_cartons"] > 0,
        "stock_cartons": p["stock_cartons"],
    }
    if p["stock_cartons"] <= 0 and p.get("substitute"):
        s = catalog[p["substitute"]]
        v["substitute"] = {"sku": s["sku"], "name": s["name"],
                           "price_per_carton": s["price_per_carton"],
                           "in_stock": s["stock_cartons"] > 0}
    return v


def parse_qty_unit(raw_qty, raw_unit):
    qty_s = str(raw_qty if raw_qty is not None else "1").strip().lower()
    unit = str(raw_unit or "").strip().lower()
    m = re.match(r"^([\d.]+)\s*([a-z]*)$", qty_s)
    if m:
        qty = float(m.group(1))
        unit = unit or m.group(2)
    else:
        words = qty_s.split()
        qty = HINDI_NUMBERS.get(words[0], 1) if words else 1
        unit = unit or (words[1] if len(words) > 1 else "")
    if unit in DOZEN_WORDS:
        qty, unit = qty * 12, "piece"
    elif unit in PIECE_WORDS:
        unit = "piece"
    else:
        unit = "carton"
    return (int(qty) if float(qty).is_integer() else qty), unit


def parse_items(raw):
    """Accept a JSON list or a string like 'noodles:2, DET-1K:1 carton; soap:10 packet'."""
    if isinstance(raw, str):
        s = raw.strip()
        if s.startswith("["):
            try:
                raw = json.loads(s)
            except ValueError:
                pass
    if isinstance(raw, list):
        out = []
        for it in raw:
            if isinstance(it, dict):
                out.append({"item": it.get("sku") or it.get("item") or it.get("name") or "",
                            "qty": it.get("qty", it.get("quantity", 1)), "unit": it.get("unit")})
            else:
                out.extend(parse_items(str(it)))
        return out
    out = []
    for chunk in re.split(r"[;,\n]", str(raw or "")):
        chunk = chunk.strip()
        if not chunk:
            continue
        if ":" in chunk:
            name, rest = chunk.split(":", 1)
        else:  # "2 carton noodles"
            m = re.match(r"^([\d.]+\s*[a-z]*)\s+(.*)$", chunk.lower())
            name, rest = (m.group(2), m.group(1)) if m else (chunk, "1")
        rest = rest.strip().split(None, 1)
        out.append({"item": name.strip(), "qty": rest[0] if rest else 1,
                    "unit": rest[1] if len(rest) > 1 else None})
    return out


def build_quote(retailer, p):
    catalog = products()
    repeat = str(p.get("repeat_last", "")).lower() in {"1", "true", "yes", "haan"}
    items = ([{"item": i["sku"], "qty": i["qty"], "unit": "carton"} for i in retailer["last_order"]]
             if repeat else parse_items(p.get("items")))
    if not items:
        return None, "No items given. Pass items (e.g. 'noodles:2, detergent:1') or repeat_last=true."

    lines, issues = [], []
    for it in items:
        matches = match_products(it["item"], catalog)
        if not matches:
            issues.append({"item": it["item"], "problem": "not_found",
                           "hint": "We don't stock this. Ask them to name it differently or skip it."})
            continue
        score, prod = matches[0]
        if score < 0.8 and len(matches) > 1 and matches[1][0] >= score - 0.05:
            issues.append({"item": it["item"], "problem": "ambiguous",
                           "options": [m[1]["name"] for m in matches]})
            continue
        qty, unit = parse_qty_unit(it["qty"], it["unit"])
        cartons_needed = qty if unit == "carton" else qty / prod["pcs_per_carton"]
        if prod["stock_cartons"] <= 0:
            issue = {"item": prod["name"], "sku": prod["sku"], "problem": "out_of_stock"}
            if prod.get("substitute"):
                sub = catalog[prod["substitute"]]
                issue["substitute"] = {"sku": sub["sku"], "name": sub["name"],
                                       "price_per_carton": sub["price_per_carton"]}
            issues.append(issue)
            continue
        if cartons_needed > prod["stock_cartons"]:
            issues.append({"item": prod["name"], "sku": prod["sku"], "problem": "low_stock",
                           "available_cartons": prod["stock_cartons"]})
            continue
        price = prod["price_per_carton"] if unit == "carton" else prod["price_per_carton"] / prod["pcs_per_carton"]
        lines.append({"sku": prod["sku"], "name": prod["name"], "qty": qty, "unit": unit,
                      "unit_price": round(price, 2), "amount": round(qty * price, 2),
                      "cartons": round(cartons_needed, 3)})

    total = round(sum(l["amount"] for l in lines), 2)
    free = []
    sc = seed.SCHEME
    trig = next((l for l in lines if l["sku"] == sc["trigger_sku"] and l["unit"] == "carton"), None)
    if trig and trig["qty"] >= sc["min_qty"]:
        fp = catalog[sc["free_sku"]]
        free.append({"sku": fp["sku"], "name": fp["name"],
                     "qty": sc["free_qty"] * int(trig["qty"] // sc["min_qty"]), "unit": "carton",
                     "scheme": sc["id"]})

    new_outstanding = retailer["outstanding"] + total
    over_limit = new_outstanding > retailer["credit_limit"]
    readback = ", ".join(
        f"{int(l['qty']) if float(l['qty']).is_integer() else l['qty']} {l['unit']} {l['name']}" for l in lines
    )
    return {
        "retailer_id": retailer["retailer_id"],
        "lines": lines,
        "free_items": free,
        "issues": issues,
        "total": total,
        "total_text": rupees(total),
        "readback_text": readback,
        "credit_limit": retailer["credit_limit"],
        "outstanding_before": retailer["outstanding"],
        "outstanding_after": new_outstanding,
        "over_credit_limit": over_limit,
        "delivery_day": next_delivery_day(),
        "scheme_applied": bool(free),
    }, None


# ---------------------------------------------------------------- routes

@app.get("/health")
def health():
    return jsonify({"ok": True, "time": now_ist().isoformat()})


@app.route("/retailer", methods=["GET", "POST"])
def retailer():
    r = find_retailer(params())
    if not r:
        return err("Retailer not found. Pass retailer_id or phone.", 404)
    catalog = products()
    last = [f"{i['qty']} carton {catalog[i['sku']]['name']}" for i in r["last_order"]]
    return jsonify({
        "ok": True,
        **{k: r[k] for k in ("retailer_id", "shop_name", "owner_name", "area", "beat_day",
                             "credit_limit", "outstanding")},
        "credit_available": max(r["credit_limit"] - r["outstanding"], 0),
        "outstanding_text": rupees(r["outstanding"]),
        "last_order_text": ", ".join(last),
        "last_order": r["last_order"],
        "distributor_name": seed.DISTRIBUTOR["name"],
        "salesman_name": seed.DISTRIBUTOR["salesman"],
        "scheme_text": seed.SCHEME["text"],
        "delivery_day": next_delivery_day(),
    })


@app.get("/catalog")
def catalog():
    cat = products()
    return jsonify({"ok": True, "products": [product_view(p, cat) for p in cat.values()]})


@app.route("/stock", methods=["GET", "POST"])
def stock():
    q = params().get("item") or params().get("query") or params().get("q")
    if not q:
        return err("Pass item, e.g. ?item=chai patti")
    cat = products()
    matches = match_products(q, cat)
    if not matches:
        return jsonify({"ok": True, "found": False, "query": q,
                        "message": "Ye item hamare paas nahi hai."})
    return jsonify({"ok": True, "found": True, "query": q,
                    "matches": [dict(product_view(p, cat), match_score=s) for s, p in matches]})


@app.route("/quote", methods=["GET", "POST"])
def quote():
    p = params()
    r = find_retailer(p)
    if not r:
        return err("Retailer not found. Pass retailer_id or phone.", 404)
    q, problem = build_quote(r, p)
    if problem:
        return err(problem)
    return jsonify({"ok": True, **q})


@app.post("/order")
def order():
    p = params()
    r = find_retailer(p)
    if not r:
        return err("Retailer not found. Pass retailer_id or phone.", 404)
    q, problem = build_quote(r, p)
    if problem:
        return err(problem)
    if not q["lines"]:
        return err("Nothing orderable. Fix the issues first.", 422, issues=q["issues"])

    status = "pending_approval" if q["over_credit_limit"] else "confirmed"
    order_id = "ORD-" + uuid.uuid4().hex[:6].upper()
    doc = {**q, "order_id": order_id, "status": status, "created_at": now_ist().isoformat(),
           "call_id": p.get("call_id"), "notes": p.get("notes")}

    cat = products()
    for line in q["lines"] + q["free_items"]:
        prod = cat[line["sku"]]
        used = line.get("cartons", line["qty"])
        prod["stock_cartons"] = round(max(prod["stock_cartons"] - used, 0), 3)
        save_product(prod)
    r["outstanding"] = q["outstanding_after"]
    r["last_order"] = [{"sku": l["sku"], "qty": l["qty"]} for l in q["lines"] if l["unit"] == "carton"] \
        or r["last_order"]
    save_retailer(r)
    db().execute("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?)",
                 (order_id, r["retailer_id"], doc["created_at"], status, q["total"], json.dumps(doc)))
    db().commit()

    msg = (f"Order {order_id} confirm. Total {q['total_text']}, delivery {q['delivery_day']}."
           if status == "confirmed" else
           f"Order {order_id} note ho gaya, lekin credit limit se upar hai, "
           f"{seed.DISTRIBUTOR['salesman']} ji approve karke confirm karenge.")
    return jsonify({"ok": True, "order_id": order_id, "status": status, "message": msg, **q})


def _event(kind, required):
    p = params()
    r = find_retailer(p)
    if not r:
        return err("Retailer not found. Pass retailer_id or phone.", 404)
    missing = [k for k in required if not p.get(k)]
    if missing:
        return err(f"Missing: {', '.join(missing)}")
    eid = kind[:3].upper() + "-" + uuid.uuid4().hex[:6].upper()
    doc = {"event_id": eid, "retailer_id": r["retailer_id"], "shop_name": r["shop_name"],
           "kind": kind, "created_at": now_ist().isoformat(),
           **{k: v for k, v in p.items() if k not in ("retailer_id", "phone")}}
    db().execute("INSERT INTO events VALUES (?, ?, ?, ?, ?)",
                 (eid, r["retailer_id"], kind, doc["created_at"], json.dumps(doc)))
    db().commit()
    return jsonify({"ok": True, "event_id": eid, "assigned_to": seed.DISTRIBUTOR["salesman"]})


@app.post("/callback")
def callback():
    return _event("callback", ["when"])


@app.post("/escalation")
def escalation():
    return _event("escalation", ["type"])


@app.get("/orders")
def orders():
    rows = db().execute("SELECT doc FROM orders ORDER BY created_at DESC LIMIT 200").fetchall()
    ev = db().execute("SELECT doc FROM events ORDER BY created_at DESC LIMIT 200").fetchall()
    return jsonify({"ok": True, "orders": [json.loads(r["doc"]) for r in rows],
                    "events": [json.loads(r["doc"]) for r in ev]})


BATCH_COLUMNS = ["contact_number", "retailer_id", "owner_name", "shop_name", "last_order_text",
                 "outstanding_text", "scheme_text", "delivery_day", "distributor_name", "salesman_name"]


def call_variables(r):
    """Per-call variables for the Bolna prompt ({owner_name} etc.)."""
    cat = products()
    return {
        "contact_number": r["phone"],
        "retailer_id": r["retailer_id"],
        "owner_name": r["owner_name"],
        "shop_name": r["shop_name"],
        "last_order_text": ", ".join(
            f"{i['qty']} carton {cat[i['sku']]['name']}" for i in r["last_order"]) or "koi pichhla order nahi",
        "outstanding_text": rupees(r["outstanding"]),
        "scheme_text": seed.SCHEME["text"],
        "delivery_day": next_delivery_day(),
        "distributor_name": seed.DISTRIBUTOR["name"],
        "salesman_name": seed.DISTRIBUTOR["salesman"],
    }


@app.get("/batch.csv")
def batch_csv():
    """Bolna batch-call CSV. ?retailer_id=R001,R003 to pick shops; ?phone=+91... to dial
    that number instead (for testing on yourself)."""
    import csv
    import io
    p = params()
    wanted = {x.strip().upper() for x in str(p.get("retailer_id") or "").split(",") if x.strip()}
    override = str(p.get("phone") or "").strip()
    rows = [json.loads(r["doc"]) for r in db().execute("SELECT doc FROM retailers ORDER BY retailer_id")]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=BATCH_COLUMNS)
    w.writeheader()
    for r in rows:
        if wanted and r["retailer_id"] not in wanted:
            continue
        v = call_variables(r)
        if override:
            v["contact_number"] = override if override.startswith("+") else "+" + override
        w.writerow(v)
    return buf.getvalue(), 200, {"Content-Type": "text/csv; charset=utf-8",
                                 "Content-Disposition": "attachment; filename=bolna_batch.csv"}


@app.route("/call-vars", methods=["GET", "POST"])
def call_vars():
    """Same variables as one batch row, as JSON (for a single test call's user_data)."""
    r = find_retailer(params())
    if not r:
        return err("Retailer not found. Pass retailer_id or phone.", 404)
    return jsonify({"ok": True, **call_variables(r)})


def _dig(d, *path):
    for k in path:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


@app.post("/bolna-webhook")
def bolna_webhook():
    """Bolna posts the execution record several times per call; keep the latest per call."""
    key = os.environ.get("WEBHOOK_KEY")
    if key and request.args.get("key") != key:
        return err("Bad key", 403)
    body = request.get_json(silent=True) or {}
    exec_id = body.get("id") or body.get("execution_id")
    if not exec_id:
        return err("No execution id in payload")
    recipient = (_dig(body, "context_details", "recipient_data") or body.get("user_data")
                 or body.get("recipient_data") or {})
    phone = (_dig(body, "telephony_data", "to_number") or _dig(body, "context_details", "recipient_phone_number")
             or body.get("user_number") or recipient.get("contact_number"))
    r = find_retailer({"retailer_id": recipient.get("retailer_id"), "phone": phone})
    row = db().execute("SELECT doc FROM calls WHERE execution_id = ?", (exec_id,)).fetchone()
    doc = json.loads(row["doc"]) if row else {}
    doc.update({k: v for k, v in body.items() if v not in (None, "", [], {})})
    doc["_retailer_id"] = r["retailer_id"] if r else doc.get("_retailer_id")
    doc["_received_at"] = now_ist().isoformat()
    db().execute("INSERT OR REPLACE INTO calls VALUES (?, ?, ?, ?, ?)",
                 (exec_id, doc["_retailer_id"], doc.get("status"), doc["_received_at"], json.dumps(doc)))
    db().commit()
    return jsonify({"ok": True})


@app.get("/calls")
def calls():
    rows = db().execute("SELECT doc FROM calls ORDER BY updated_at DESC LIMIT 100").fetchall()
    return jsonify({"ok": True, "calls": [json.loads(r["doc"]) for r in rows]})


@app.post("/reset")
def reset():
    key = os.environ.get("RESET_KEY")
    if key and params().get("key") != key:
        return err("Bad key", 403)
    init_db(force=True)
    return jsonify({"ok": True, "message": "Seed data reloaded."})


@app.get("/")
def dashboard():
    from html import escape
    rows = [json.loads(r["doc"]) for r in
            db().execute("SELECT doc FROM orders ORDER BY created_at DESC LIMIT 50").fetchall()]
    ev = [json.loads(r["doc"]) for r in
          db().execute("SELECT doc FROM events ORDER BY created_at DESC LIMIT 50").fetchall()]
    shops = {json.loads(r["doc"])["retailer_id"]: json.loads(r["doc"])
             for r in db().execute("SELECT doc FROM retailers").fetchall()}

    def tr(cells):
        return "<tr>" + "".join(f"<td>{escape(str(c))}</td>" for c in cells) + "</tr>"

    order_rows = "".join(tr([
        o["order_id"], o["created_at"][:16].replace("T", " "), shops.get(o["retailer_id"], {}).get("shop_name", ""),
        o["readback_text"], o["total_text"], o["status"]]) for o in rows) or \
        "<tr><td colspan=6>No orders yet</td></tr>"
    event_rows = "".join(tr([
        e["event_id"], e["created_at"][:16].replace("T", " "), e["shop_name"], e["kind"],
        ", ".join(f"{k}: {v}" for k, v in e.items()
                  if k not in ("event_id", "created_at", "shop_name", "kind", "retailer_id"))]) for e in ev) or \
        "<tr><td colspan=5>No callbacks or escalations yet</td></tr>"
    shop_rows = "".join(tr([
        s["retailer_id"], s["shop_name"], s["owner_name"], s["area"], rupees(s["outstanding"]),
        rupees(s["credit_limit"])]) for s in shops.values())
    calls_ = [json.loads(r["doc"]) for r in
              db().execute("SELECT doc FROM calls ORDER BY updated_at DESC LIMIT 50").fetchall()]

    def call_outcome(c):
        ex = c.get("extracted_data")
        if isinstance(ex, dict) and ex:
            flat = []
            for k, v in ex.items():
                if isinstance(v, dict):
                    flat += [f"{kk}: {vv.get('subjective', vv) if isinstance(vv, dict) else vv}"
                             for kk, vv in v.items()]
                else:
                    flat.append(f"{k}: {v}")
            return "; ".join(flat)[:400]
        return (c.get("summary") or "")[:400]

    call_rows = "".join(tr([
        c["_received_at"][:16].replace("T", " "),
        shops.get(c.get("_retailer_id"), {}).get("shop_name", "—"),
        c.get("status", ""),
        c.get("conversation_duration") or _dig(c, "telephony_data", "duration") or "",
        call_outcome(c)]) for c in calls_) or "<tr><td colspan=5>No calls reported yet</td></tr>"

    return f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(seed.DISTRIBUTOR['name'])} · voice orders</title>
<meta http-equiv="refresh" content="15">
<style>
 body{{font:15px/1.45 system-ui,sans-serif;margin:24px;color:#1f2328;background:#fafafa}}
 h1{{font-size:20px;margin:0 0 4px}} h2{{font-size:16px;margin:28px 0 8px}}
 p{{color:#59636e;margin:0 0 16px}}
 table{{border-collapse:collapse;width:100%;background:#fff;border:1px solid #d1d9e0}}
 th,td{{text-align:left;padding:8px 10px;border-bottom:1px solid #eef1f4;vertical-align:top}}
 th{{background:#f6f8fa;font-weight:600}}
</style></head><body>
<h1>{escape(seed.DISTRIBUTOR['name'])} — voice orders</h1>
<p>Demo data. Refreshes every 15 seconds.</p>
<h2>Orders</h2><table><tr><th>Order</th><th>Time (IST)</th><th>Shop</th><th>Items</th><th>Total</th><th>Status</th></tr>{order_rows}</table>
<h2>Calls (from Bolna)</h2><table><tr><th>Updated (IST)</th><th>Shop</th><th>Status</th><th>Seconds</th><th>Outcome</th></tr>{call_rows}</table>
<h2>Callbacks &amp; escalations</h2><table><tr><th>ID</th><th>Time (IST)</th><th>Shop</th><th>Type</th><th>Details</th></tr>{event_rows}</table>
<h2>Shops</h2><table><tr><th>ID</th><th>Shop</th><th>Owner</th><th>Area</th><th>Outstanding</th><th>Credit limit</th></tr>{shop_rows}</table>
</body></html>"""


init_db()

if __name__ == "__main__":
    app.run(port=int(os.environ.get("PORT", 5055)), debug=True)

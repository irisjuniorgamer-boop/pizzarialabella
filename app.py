from flask import Flask, render_template, request, jsonify, send_from_directory
import sqlite3, os, datetime, json

DB_PATH = os.environ.get("LABELLA_DB", "labella.db")

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = db()
    cur = conn.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_no TEXT NOT NULL,
        created_at TEXT NOT NULL,
        status TEXT NOT NULL,
        order_type TEXT NOT NULL,
        payment_method TEXT NOT NULL,
        customer_name TEXT NOT NULL,
        customer_phone TEXT,
        neighborhood TEXT,
        street TEXT,
        number TEXT,
        complement TEXT,
        reference TEXT,
        notes TEXT,
        subtotal REAL NOT NULL,
        delivery_fee REAL NOT NULL,
        total REAL NOT NULL
    )""")
    cur.execute("""
    CREATE TABLE IF NOT EXISTS order_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id INTEGER NOT NULL,
        item_name TEXT NOT NULL,
        size TEXT,
        qty INTEGER NOT NULL,
        unit_price REAL NOT NULL,
        line_total REAL NOT NULL,
        options_json TEXT,
        FOREIGN KEY(order_id) REFERENCES orders(id)
    )""")
    conn.commit()
    conn.close()

def today_str():
    return datetime.datetime.now().strftime("%Y%m%d")

def next_order_no(conn):
    prefix = today_str()
    cur = conn.cursor()
    cur.execute("SELECT order_no FROM orders WHERE order_no LIKE ? ORDER BY order_no DESC LIMIT 1", (prefix+"-%",))
    row = cur.fetchone()
    if not row:
        return f"{prefix}-001"
    last = row["order_no"].split("-")[-1]
    try:
        n = int(last) + 1
    except:
        n = 1
    return f"{prefix}-{n:03d}"

app = Flask(__name__)
init_db()

@app.get("/")
def home():
    return render_template("index.html")

@app.get("/admin")
def admin():
    return render_template("admin.html")

@app.get("/service-worker.js")
def sw():
    return send_from_directory("static", "service-worker.js")

@app.get("/manifest.webmanifest")
def manifest():
    return send_from_directory("static", "manifest.webmanifest")

@app.get("/api/store")
def store():
    with open(os.path.join(app.static_folder, "menu.json"), "r", encoding="utf-8") as f:
        data = json.load(f)
    return jsonify(data)

@app.post("/api/orders")
def create_order():
    payload = request.get_json(force=True)
    customer = payload.get("customer", {})
    cart = payload.get("cart", {})
    order_type = payload.get("order_type")
    payment_method = payload.get("payment_method")

    if not order_type or not payment_method:
        return jsonify({"error": "Missing order_type or payment_method"}), 400
    if not customer.get("name"):
        return jsonify({"error": "Missing customer.name"}), 400
    if order_type == "ENTREGA":
        if not customer.get("neighborhood") or not customer.get("street") or not customer.get("number"):
            return jsonify({"error": "Missing delivery address fields"}), 400

    subtotal = 0.0
    items_rows = []
    for it in cart.get("items", []):
        qty = int(it.get("qty", 1))
        unit = float(it.get("unit_price", 0))
        line = qty * unit
        subtotal += line
        items_rows.append((it.get("name","Item"), it.get("size"), qty, unit, line, json.dumps(it.get("options", []), ensure_ascii=False)))
    for extra in cart.get("extras", []):
        qty = int(extra.get("qty", 1))
        unit = float(extra.get("unit_price", 0))
        line = qty * unit
        subtotal += line
        items_rows.append((extra.get("name","Extra"), None, qty, unit, line, json.dumps(extra.get("options", []), ensure_ascii=False)))

    delivery_fee = float(cart.get("delivery_fee", 0))
    total = subtotal + delivery_fee

    conn = db()
    order_no = next_order_no(conn)
    now = datetime.datetime.now().isoformat(timespec="seconds")
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO orders(
            order_no, created_at, status, order_type, payment_method,
            customer_name, customer_phone, neighborhood, street, number,
            complement, reference, notes, subtotal, delivery_fee, total
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, (
        order_no, now, "NOVO", order_type, payment_method,
        customer.get("name",""), customer.get("phone",""),
        customer.get("neighborhood"), customer.get("street"), customer.get("number"),
        customer.get("complement"), customer.get("reference"), customer.get("notes",""),
        subtotal, delivery_fee, total
    ))
    order_id = cur.lastrowid
    for row in items_rows:
        cur.execute("""
            INSERT INTO order_items(order_id,item_name,size,qty,unit_price,line_total,options_json)
            VALUES (?,?,?,?,?,?,?)
        """, (order_id,)+row)
    conn.commit()
    conn.close()

    return jsonify({"ok": True, "order_no": order_no})

@app.get("/api/orders")
def list_orders():
    status = request.args.get("status")
    date = request.args.get("date")  # YYYY-MM-DD
    conn = db()
    cur = conn.cursor()
    q = "SELECT * FROM orders WHERE 1=1"
    params = []
    if status:
        q += " AND status=?"
        params.append(status)
    if date:
        q += " AND substr(created_at,1,10)=?"
        params.append(date)
    q += " ORDER BY created_at DESC LIMIT 200"
    cur.execute(q, params)
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return jsonify(rows)

@app.get("/api/orders/<order_no>")
def get_order(order_no):
    conn = db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM orders WHERE order_no=?", (order_no,))
    o = cur.fetchone()
    if not o:
        conn.close()
        return jsonify({"error":"Not found"}), 404
    cur.execute("SELECT * FROM order_items WHERE order_id=? ORDER BY id", (o["id"],))
    items = [dict(r) for r in cur.fetchall()]
    conn.close()
    return jsonify({"order": dict(o), "items": items})

@app.post("/api/orders/<order_no>/status")
def set_status(order_no):
    payload = request.get_json(force=True)
    new_status = payload.get("status")
    if new_status not in ("NOVO","CONFIRMADO","CANCELADO"):
        return jsonify({"error":"Invalid status"}), 400
    conn = db()
    cur = conn.cursor()
    cur.execute("UPDATE orders SET status=? WHERE order_no=?", (new_status, order_no))
    conn.commit()
    conn.close()
    return jsonify({"ok": True})

@app.get("/api/finance/summary")
def finance_summary():
    date_from = request.args.get("from")
    date_to = request.args.get("to")
    if not date_from:
        date_from = datetime.date.today().isoformat()
    if not date_to:
        date_to = datetime.date.today().isoformat()
    conn = db()
    cur = conn.cursor()
    cur.execute("""
        SELECT COUNT(*) as orders, COALESCE(SUM(total),0) as total
        FROM orders
        WHERE status='CONFIRMADO'
          AND substr(created_at,1,10) BETWEEN ? AND ?
    """, (date_from, date_to))
    base = cur.fetchone()
    cur.execute("""
        SELECT payment_method, COUNT(*) as orders, COALESCE(SUM(total),0) as total
        FROM orders
        WHERE status='CONFIRMADO'
          AND substr(created_at,1,10) BETWEEN ? AND ?
        GROUP BY payment_method
    """, (date_from, date_to))
    by_pay = [dict(r) for r in cur.fetchall()]
    cur.execute("""
        SELECT order_type, COUNT(*) as orders, COALESCE(SUM(total),0) as total
        FROM orders
        WHERE status='CONFIRMADO'
          AND substr(created_at,1,10) BETWEEN ? AND ?
        GROUP BY order_type
    """, (date_from, date_to))
    by_type = [dict(r) for r in cur.fetchall()]
    conn.close()
    return jsonify({
        "from": date_from, "to": date_to,
        "orders": int(base["orders"]), "total": float(base["total"]),
        "by_payment": by_pay,
        "by_type": by_type
    })

@app.get("/api/finance/export.csv")
def finance_export():
    import csv, io
    date_from = request.args.get("from")
    date_to = request.args.get("to")
    if not date_from:
        date_from = datetime.date.today().isoformat()
    if not date_to:
        date_to = datetime.date.today().isoformat()
    conn = db()
    cur = conn.cursor()
    cur.execute("""
        SELECT order_no, created_at, status, order_type, payment_method,
               customer_name, neighborhood, street, number, total
        FROM orders
        WHERE status='CONFIRMADO'
          AND substr(created_at,1,10) BETWEEN ? AND ?
        ORDER BY created_at DESC
    """, (date_from, date_to))
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["order_no","created_at","status","order_type","payment_method","customer_name","neighborhood","street","number","total"])
    for r in cur.fetchall():
        w.writerow([r["order_no"], r["created_at"], r["status"], r["order_type"], r["payment_method"],
                    r["customer_name"], r["neighborhood"], r["street"], r["number"], f"{r['total']:.2f}"])
    conn.close()
    return app.response_class(out.getvalue(), mimetype="text/csv; charset=utf-8")

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=True)

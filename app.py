from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from functools import wraps
from pathlib import Path
from typing import Any, Callable

from flask import Flask, g, jsonify, render_template, request, session
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB = BASE_DIR / "brewflow.db"
TAX_RATE = 0.07


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY="brewflow-demo-secret-change-before-production",
        DATABASE=str(DEFAULT_DB),
        JSON_SORT_KEYS=False,
    )
    if test_config:
        app.config.update(test_config)

    @app.teardown_appcontext
    def close_db(_exc: BaseException | None = None) -> None:
        db = g.pop("db", None)
        if db is not None:
            db.close()

    @app.route("/")
    def index():
        return render_template("index.html")

    def get_db() -> sqlite3.Connection:
        if "db" not in g:
            g.db = sqlite3.connect(app.config["DATABASE"])
            g.db.row_factory = sqlite3.Row
            g.db.execute("PRAGMA foreign_keys = ON")
        return g.db

    def now_iso() -> str:
        return datetime.now().replace(microsecond=0).isoformat(sep=" ")

    def log_action(user_id: int | None, action: str, details: str) -> None:
        db = get_db()
        db.execute(
            "INSERT INTO audit_logs(user_id, action, details, created_at) VALUES (?, ?, ?, ?)",
            (user_id, action, details, now_iso()),
        )
        db.commit()

    def role_required(*allowed_roles: str):
        def decorator(fn: Callable[..., Any]):
            @wraps(fn)
            def wrapper(*args: Any, **kwargs: Any):
                if "user_id" not in session:
                    return jsonify(error="Authentication required."), 401
                if session.get("role") not in allowed_roles:
                    log_action(session.get("user_id"), "ACCESS_DENIED", request.path)
                    return jsonify(error="You do not have permission to access this screen or action."), 403
                return fn(*args, **kwargs)

            return wrapper

        return decorator

    def auth_required(fn: Callable[..., Any]):
        @wraps(fn)
        def wrapper(*args: Any, **kwargs: Any):
            if "user_id" not in session:
                return jsonify(error="Authentication required."), 401
            return fn(*args, **kwargs)

        return wrapper

    @app.post("/api/login")
    def login():
        payload = request.get_json(silent=True) or {}
        username = str(payload.get("username", "")).strip()
        password = str(payload.get("password", ""))
        db = get_db()
        user = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if not user or not check_password_hash(user["password_hash"], password):
            log_action(None, "LOGIN_FAILED", f"username={username or '(blank)'}")
            return jsonify(error="Invalid username or password. Please try again."), 401
        if user["status"] != "active":
            log_action(user["id"], "LOGIN_DISABLED", username)
            return jsonify(error="This account is disabled. Contact a manager or administrator."), 403
        session.clear()
        session.update(user_id=user["id"], name=user["name"], role=user["role"], username=user["username"])
        log_action(user["id"], "LOGIN_SUCCESS", f"role={user['role']}")
        return jsonify(user={"name": user["name"], "role": user["role"], "username": user["username"]})

    @app.post("/api/logout")
    @auth_required
    def logout():
        user_id = session.get("user_id")
        log_action(user_id, "LOGOUT", "User ended session")
        session.clear()
        return jsonify(message="Logged out successfully.")

    @app.get("/api/session")
    def current_session():
        if "user_id" not in session:
            return jsonify(authenticated=False)
        return jsonify(
            authenticated=True,
            user={"name": session["name"], "role": session["role"], "username": session["username"]},
        )

    @app.get("/api/menu")
    @auth_required
    def menu():
        rows = get_db().execute(
            "SELECT id, name, category, size, price, active FROM menu_items ORDER BY category, name"
        ).fetchall()
        return jsonify(items=[dict(r) for r in rows])

    @app.get("/api/dashboard")
    @auth_required
    def dashboard():
        db = get_db()
        active_orders = db.execute(
            "SELECT COUNT(*) AS c FROM orders WHERE status NOT IN ('Completed', 'Paid', 'Cancelled')"
        ).fetchone()["c"]
        completed = db.execute(
            "SELECT COUNT(*) AS c FROM orders WHERE status IN ('Completed', 'Paid')"
        ).fetchone()["c"]
        sales = db.execute("SELECT COALESCE(SUM(amount), 0) AS total FROM payments").fetchone()["total"]
        low_stock = db.execute(
            "SELECT COUNT(*) AS c FROM inventory WHERE quantity <= reorder_level"
        ).fetchone()["c"]
        recent = db.execute(
            "SELECT order_no, status, total, created_at FROM orders ORDER BY id DESC LIMIT 5"
        ).fetchall()
        best = db.execute(
            """
            SELECT m.name, COALESCE(SUM(oi.quantity), 0) qty
            FROM menu_items m LEFT JOIN order_items oi ON oi.menu_item_id=m.id
            GROUP BY m.id ORDER BY qty DESC, m.name LIMIT 3
            """
        ).fetchall()
        return jsonify(
            active_orders=active_orders,
            completed_today=completed,
            daily_sales=round(float(sales), 2),
            low_stock=low_stock,
            recent_orders=[dict(r) for r in recent],
            best_sellers=[dict(r) for r in best],
        )

    @app.post("/api/orders")
    @role_required("cashier", "manager", "administrator")
    def create_order():
        payload = request.get_json(silent=True) or {}
        items = payload.get("items") or []
        if not items:
            return jsonify(error="Please add at least one menu item before submitting the order."), 400
        db = get_db()
        normalized: list[dict[str, Any]] = []
        subtotal = 0.0
        for item in items:
            try:
                menu_id = int(item.get("menu_item_id"))
                quantity = int(item.get("quantity", 1))
            except (TypeError, ValueError):
                return jsonify(error="Invalid menu item or quantity."), 400
            if quantity < 1 or quantity > 20:
                return jsonify(error="Quantity must be between 1 and 20."), 400
            menu_item = db.execute("SELECT * FROM menu_items WHERE id=?", (menu_id,)).fetchone()
            if not menu_item or not menu_item["active"]:
                return jsonify(error="The selected menu item is currently unavailable. Please choose another item."), 400
            line_total = round(float(menu_item["price"]) * quantity, 2)
            subtotal += line_total
            normalized.append(
                {
                    "menu_item_id": menu_id,
                    "name": menu_item["name"],
                    "quantity": quantity,
                    "notes": str(item.get("notes", "")).strip()[:200],
                    "unit_price": float(menu_item["price"]),
                    "line_total": line_total,
                }
            )
        subtotal = round(subtotal, 2)
        tax = round(subtotal * TAX_RATE, 2)
        total = round(subtotal + tax, 2)
        cur = db.execute(
            "INSERT INTO orders(order_no, cashier_id, status, subtotal, tax, total, created_at) VALUES ('PENDING', ?, 'Pending', ?, ?, ?, ?)",
            (session["user_id"], subtotal, tax, total, now_iso()),
        )
        order_id = cur.lastrowid
        order_no = f"BF-{1000 + order_id}"
        db.execute("UPDATE orders SET order_no=? WHERE id=?", (order_no, order_id))
        for item in normalized:
            db.execute(
                """
                INSERT INTO order_items(order_id, menu_item_id, quantity, notes, unit_price, line_total)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    order_id,
                    item["menu_item_id"],
                    item["quantity"],
                    item["notes"],
                    item["unit_price"],
                    item["line_total"],
                ),
            )
        db.commit()
        log_action(session["user_id"], "ORDER_SUBMITTED", f"{order_no}; total={total:.2f}")
        return jsonify(
            message="Order has been submitted to the kitchen queue.",
            order={"id": order_id, "order_no": order_no, "status": "Pending", "subtotal": subtotal, "tax": tax, "total": total},
        ), 201

    def get_order_details(order_id: int) -> dict[str, Any] | None:
        db = get_db()
        order = db.execute(
            """
            SELECT o.*, u.name cashier_name FROM orders o
            JOIN users u ON u.id=o.cashier_id WHERE o.id=?
            """,
            (order_id,),
        ).fetchone()
        if not order:
            return None
        items = db.execute(
            """
            SELECT oi.id, oi.menu_item_id, m.name, m.category, oi.quantity, oi.notes, oi.unit_price, oi.line_total
            FROM order_items oi JOIN menu_items m ON m.id=oi.menu_item_id WHERE oi.order_id=?
            """,
            (order_id,),
        ).fetchall()
        result = dict(order)
        result["items"] = [dict(r) for r in items]
        return result

    @app.get("/api/orders")
    @auth_required
    def list_orders():
        status = request.args.get("status")
        db = get_db()
        sql = "SELECT id FROM orders"
        params: tuple[Any, ...] = ()
        if status:
            sql += " WHERE status=?"
            params = (status,)
        sql += " ORDER BY id DESC"
        ids = [r["id"] for r in db.execute(sql, params).fetchall()]
        return jsonify(orders=[get_order_details(i) for i in ids])

    @app.get("/api/orders/<int:order_id>")
    @auth_required
    def order_detail(order_id: int):
        order = get_order_details(order_id)
        if not order:
            return jsonify(error="Order not found."), 404
        return jsonify(order=order)

    @app.patch("/api/orders/<int:order_id>/status")
    @role_required("kitchen", "manager", "administrator")
    def update_order_status(order_id: int):
        payload = request.get_json(silent=True) or {}
        new_status = payload.get("status")
        allowed = {"Pending", "In Preparation", "Ready", "Completed"}
        if new_status not in allowed:
            return jsonify(error="Invalid order status."), 400
        db = get_db()
        order = db.execute("SELECT order_no, status FROM orders WHERE id=?", (order_id,)).fetchone()
        if not order:
            return jsonify(error="Order not found."), 404
        if order["status"] == "Paid":
            return jsonify(error="A paid order cannot be changed."), 409
        db.execute("UPDATE orders SET status=? WHERE id=?", (new_status, order_id))
        db.commit()
        log_action(session["user_id"], "ORDER_STATUS_UPDATED", f"{order['order_no']}: {order['status']} -> {new_status}")
        return jsonify(message=f"Order status updated to {new_status}.", status=new_status)

    def deduct_inventory_for_order(order_id: int) -> list[dict[str, Any]]:
        db = get_db()
        item_rows = db.execute(
            "SELECT menu_item_id, quantity, notes FROM order_items WHERE order_id=?", (order_id,)
        ).fetchall()
        for item in item_rows:
            mappings = db.execute(
                "SELECT inventory_id, qty_per_sale FROM menu_inventory WHERE menu_item_id=?", (item["menu_item_id"],)
            ).fetchall()
            for mapping in mappings:
                db.execute(
                    "UPDATE inventory SET quantity = MAX(0, quantity - ?) WHERE id=?",
                    (float(mapping["qty_per_sale"]) * int(item["quantity"]), mapping["inventory_id"]),
                )
            if "oat milk" in (item["notes"] or "").lower():
                oat = db.execute("SELECT id FROM inventory WHERE name='Oat Milk'").fetchone()
                if oat:
                    db.execute("UPDATE inventory SET quantity=MAX(0, quantity-1) WHERE id=?", (oat["id"],))
        db.commit()
        lows = db.execute(
            "SELECT id, name, quantity, unit, reorder_level FROM inventory WHERE quantity <= reorder_level ORDER BY name"
        ).fetchall()
        return [dict(r) for r in lows]

    @app.post("/api/orders/<int:order_id>/payment")
    @role_required("cashier", "manager", "administrator")
    def record_payment(order_id: int):
        payload = request.get_json(silent=True) or {}
        method = str(payload.get("method", "")).strip()
        try:
            amount = round(float(payload.get("amount", 0)), 2)
        except (TypeError, ValueError):
            return jsonify(error="Enter a valid payment amount."), 400
        if method not in {"Cash", "Card", "Mobile"}:
            return jsonify(error="Select a valid payment method."), 400
        db = get_db()
        order = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if not order:
            return jsonify(error="Order not found."), 404
        existing = db.execute("SELECT id FROM payments WHERE order_id=?", (order_id,)).fetchone()
        if existing:
            return jsonify(error="Payment has already been recorded for this order."), 409
        if order["status"] not in {"Ready", "Completed"}:
            return jsonify(error="The order must be ready before payment can be completed."), 409
        if amount < float(order["total"]):
            return jsonify(error=f"Amount paid is less than the order total of ${order['total']:.2f}."), 400
        timestamp = now_iso()
        db.execute(
            "INSERT INTO payments(order_id, method, amount, created_at) VALUES (?, ?, ?, ?)",
            (order_id, method, float(order["total"]), timestamp),
        )
        db.execute("UPDATE orders SET status='Paid' WHERE id=?", (order_id,))
        db.commit()
        low_stock = deduct_inventory_for_order(order_id)
        log_action(session["user_id"], "PAYMENT_RECORDED", f"{order['order_no']}; {method}; ${order['total']:.2f}")
        if low_stock:
            log_action(session["user_id"], "LOW_STOCK_ALERT", ", ".join(i["name"] for i in low_stock))
        details = get_order_details(order_id)
        receipt = {
            "cafe": "Sunrise Café",
            "order_no": order["order_no"],
            "timestamp": timestamp,
            "method": method,
            "amount_received": amount,
            "change": round(amount - float(order["total"]), 2),
            "subtotal": float(order["subtotal"]),
            "tax": float(order["tax"]),
            "total": float(order["total"]),
            "items": details["items"] if details else [],
        }
        return jsonify(message="Payment was recorded and receipt is ready.", receipt=receipt, low_stock=low_stock)

    @app.get("/api/inventory")
    @role_required("inventory", "manager", "administrator")
    def inventory():
        rows = get_db().execute(
            "SELECT id, item_code, name, type, unit, quantity, reorder_level FROM inventory ORDER BY name"
        ).fetchall()
        items = []
        for row in rows:
            d = dict(row)
            d["status"] = "Low Stock" if d["quantity"] <= d["reorder_level"] else "In Stock"
            items.append(d)
        return jsonify(items=items)

    @app.get("/api/audit")
    @role_required("manager", "administrator")
    def audit():
        rows = get_db().execute(
            """
            SELECT a.id, COALESCE(u.name, 'System/Unknown') user_name, a.action, a.details, a.created_at
            FROM audit_logs a LEFT JOIN users u ON u.id=a.user_id ORDER BY a.id DESC LIMIT 100
            """
        ).fetchall()
        return jsonify(logs=[dict(r) for r in rows])

    @app.get("/api/report")
    @role_required("manager", "administrator")
    def report():
        db = get_db()
        summary = db.execute(
            """
            SELECT COUNT(DISTINCT o.id) total_orders,
                   COALESCE(SUM(p.amount), 0) gross_sales,
                   COALESCE(SUM(CASE WHEN p.method='Card' THEN p.amount ELSE 0 END),0) card_payments,
                   COALESCE(SUM(CASE WHEN p.method='Cash' THEN p.amount ELSE 0 END),0) cash_payments
            FROM orders o LEFT JOIN payments p ON p.order_id=o.id
            """
        ).fetchone()
        best = db.execute(
            """
            SELECT m.name, SUM(oi.quantity) qty FROM order_items oi
            JOIN menu_items m ON m.id=oi.menu_item_id GROUP BY m.id ORDER BY qty DESC LIMIT 1
            """
        ).fetchone()
        return jsonify(
            total_orders=summary["total_orders"],
            gross_sales=round(float(summary["gross_sales"]), 2),
            card_payments=round(float(summary["card_payments"]), 2),
            cash_payments=round(float(summary["cash_payments"]), 2),
            best_selling_item=best["name"] if best else "No sales yet",
        )

    @app.post("/api/reset-demo")
    @role_required("manager", "administrator")
    def reset_demo():
        init_db(get_db(), reset=True)
        session.clear()
        return jsonify(message="Demo data was reset. Please log in again.")

    app.get_db = get_db  # type: ignore[attr-defined]
    with app.app_context():
        init_db(get_db(), reset=False)
    return app


def init_db(db: sqlite3.Connection, reset: bool = False) -> None:
    if reset:
        db.executescript(
            """
            DROP TABLE IF EXISTS audit_logs;
            DROP TABLE IF EXISTS payments;
            DROP TABLE IF EXISTS menu_inventory;
            DROP TABLE IF EXISTS order_items;
            DROP TABLE IF EXISTS orders;
            DROP TABLE IF EXISTS inventory;
            DROP TABLE IF EXISTS menu_items;
            DROP TABLE IF EXISTS users;
            """
        )
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
        );
        CREATE TABLE IF NOT EXISTS menu_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            size TEXT NOT NULL,
            price REAL NOT NULL,
            active INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS inventory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            type TEXT NOT NULL,
            unit TEXT NOT NULL,
            quantity REAL NOT NULL,
            reorder_level REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_no TEXT NOT NULL UNIQUE,
            cashier_id INTEGER NOT NULL REFERENCES users(id),
            status TEXT NOT NULL,
            subtotal REAL NOT NULL,
            tax REAL NOT NULL,
            total REAL NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS order_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
            menu_item_id INTEGER NOT NULL REFERENCES menu_items(id),
            quantity INTEGER NOT NULL,
            notes TEXT,
            unit_price REAL NOT NULL,
            line_total REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS menu_inventory (
            menu_item_id INTEGER NOT NULL REFERENCES menu_items(id),
            inventory_id INTEGER NOT NULL REFERENCES inventory(id),
            qty_per_sale REAL NOT NULL,
            PRIMARY KEY(menu_item_id, inventory_id)
        );
        CREATE TABLE IF NOT EXISTS payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL UNIQUE REFERENCES orders(id),
            method TEXT NOT NULL,
            amount REAL NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER REFERENCES users(id),
            action TEXT NOT NULL,
            details TEXT,
            created_at TEXT NOT NULL
        );
        """
    )
    if db.execute("SELECT COUNT(*) c FROM users").fetchone()["c"]:
        db.commit()
        return

    password_hash = generate_password_hash("Brew123!")
    users = [
        ("Morgan Manager", "manager", password_hash, "manager", "active"),
        ("Casey Cashier", "cashier", password_hash, "cashier", "active"),
        ("Kai Kitchen", "kitchen", password_hash, "kitchen", "active"),
        ("Izzy Inventory", "inventory", password_hash, "inventory", "active"),
        ("Avery Admin", "admin", password_hash, "administrator", "active"),
        ("Disabled User", "disabled", password_hash, "cashier", "disabled"),
    ]
    db.executemany("INSERT INTO users(name, username, password_hash, role, status) VALUES (?, ?, ?, ?, ?)", users)

    menu = [
        ("House Coffee", "Coffee", "Medium", 2.75, 1),
        ("Latte", "Coffee", "Medium", 4.50, 1),
        ("Iced Caramel Macchiato", "Coffee", "Medium", 4.95, 1),
        ("Chai Tea Latte", "Tea", "Medium", 4.25, 1),
        ("Butter Croissant", "Pastry", "Each", 3.25, 1),
        ("Blueberry Muffin", "Pastry", "Each", 3.50, 1),
        ("Egg & Cheese Sandwich", "Breakfast", "Each", 5.95, 1),
        ("Turkey Pesto Panini", "Lunch", "Each", 8.75, 1),
        ("Bottled Water", "Beverage", "Each", 1.75, 1),
        ("Orange Juice", "Beverage", "Each", 2.95, 1),
    ]
    db.executemany("INSERT INTO menu_items(name, category, size, price, active) VALUES (?, ?, ?, ?, ?)", menu)

    inventory = [
        ("INV-001", "Espresso Beans", "Ingredient", "lb", 18, 10),
        ("INV-002", "Whole Milk", "Ingredient", "gallon", 8, 6),
        ("INV-003", "Oat Milk", "Ingredient", "carton", 4, 5),
        ("INV-004", "Caramel Syrup", "Ingredient", "bottle", 3, 3),
        ("INV-005", "Butter Croissant", "Prepared Item", "each", 12, 8),
        ("INV-006", "Bottled Water", "Packaged Product", "each", 9, 12),
        ("INV-007", "12 oz Cups", "Supply", "sleeve", 2, 3),
        ("INV-008", "Napkins", "Supply", "pack", 6, 3),
    ]
    db.executemany(
        "INSERT INTO inventory(item_code, name, type, unit, quantity, reorder_level) VALUES (?, ?, ?, ?, ?, ?)",
        inventory,
    )

    menu_ids = {r["name"]: r["id"] for r in db.execute("SELECT id,name FROM menu_items")}
    inv_ids = {r["name"]: r["id"] for r in db.execute("SELECT id,name FROM inventory")}
    mappings = [
        (menu_ids["House Coffee"], inv_ids["12 oz Cups"], 0.10),
        (menu_ids["Latte"], inv_ids["Espresso Beans"], 0.10),
        (menu_ids["Latte"], inv_ids["Whole Milk"], 0.10),
        (menu_ids["Latte"], inv_ids["12 oz Cups"], 0.10),
        (menu_ids["Iced Caramel Macchiato"], inv_ids["Espresso Beans"], 0.10),
        (menu_ids["Iced Caramel Macchiato"], inv_ids["Whole Milk"], 0.10),
        (menu_ids["Iced Caramel Macchiato"], inv_ids["Caramel Syrup"], 0.10),
        (menu_ids["Butter Croissant"], inv_ids["Butter Croissant"], 1.0),
        (menu_ids["Bottled Water"], inv_ids["Bottled Water"], 1.0),
    ]
    db.executemany("INSERT INTO menu_inventory(menu_item_id, inventory_id, qty_per_sale) VALUES (?, ?, ?)", mappings)
    db.commit()


if __name__ == "__main__":
    app = create_app()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), debug=False)

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

APP_DIR = Path(__file__).resolve().parent
DB_PATH = os.getenv("DATABASE_PATH", str(APP_DIR.parent / "sharebite.db"))
MATCH_WINDOW_MINUTES = 10
SOLO_DELIVERY_FEE = 30
SHARED_DELIVERY_FEE = 15

app = FastAPI(
    title="ShareBite Demo API",
    description="A simulated neighbourhood food-order matching API.",
    version="1.0.0",
)

origins = [x.strip().rstrip("/") for x in os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if x.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_origin_regex=r"https://[a-z0-9-]+\.vercel\.app",
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def connect():
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with connect() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id TEXT PRIMARY KEY,
            customer_key TEXT NOT NULL,
            customer_label TEXT NOT NULL,
            restaurant TEXT NOT NULL,
            building TEXT NOT NULL,
            item_name TEXT NOT NULL,
            item_price INTEGER NOT NULL,
            sharebite INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            match_id TEXT,
            confirmed INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'searching'
        )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_match ON orders(restaurant, building, sharebite, match_id, created_at)")
        conn.commit()


@app.on_event("startup")
def startup():
    init_db()


class OrderCreate(BaseModel):
    customer_key: str = Field(pattern="^[AB]$")
    restaurant: str = Field(min_length=2, max_length=80)
    building: str = Field(min_length=2, max_length=100)
    item_name: str = Field(min_length=2, max_length=100)
    item_price: int = Field(ge=1, le=10000)
    sharebite: bool = True


class ConfirmRequest(BaseModel):
    customer_key: str = Field(pattern="^[AB]$")


class StatusRequest(BaseModel):
    status: str


def maybe_match(conn: sqlite3.Connection, new_order: sqlite3.Row):
    if not new_order["sharebite"] or new_order["match_id"]:
        return
    cutoff = (datetime.fromisoformat(new_order["created_at"]) - timedelta(minutes=MATCH_WINDOW_MINUTES)).isoformat()
    candidates = conn.execute("""
        SELECT * FROM orders
        WHERE id != ? AND customer_key != ? AND restaurant = ? AND building = ?
          AND sharebite = 1 AND match_id IS NULL AND status = 'searching'
          AND created_at >= ?
        ORDER BY created_at ASC
    """, (new_order["id"], new_order["customer_key"], new_order["restaurant"], new_order["building"], cutoff)).fetchall()
    if candidates:
        other = candidates[0]
        match_id = str(uuid4())
        conn.execute("UPDATE orders SET match_id=?, status='matched' WHERE id IN (?, ?)",
                     (match_id, new_order["id"], other["id"]))


def order_view(row: sqlite3.Row, conn: sqlite3.Connection):
    match = None
    if row["match_id"]:
        peers = conn.execute("SELECT * FROM orders WHERE match_id=? ORDER BY created_at", (row["match_id"],)).fetchall()
        match = {
            "id": row["match_id"],
            "count": len(peers),
            "restaurant": row["restaurant"],
            "building": row["building"],
            "orders": [
                {
                    "is_you": p["customer_key"] == row["customer_key"],
                    "label": "Your order" if p["customer_key"] == row["customer_key"] else "Nearby customer",
                    "item_name": p["item_name"] if p["customer_key"] == row["customer_key"] else "Another separately packed order",
                    "item_price": p["item_price"] if p["customer_key"] == row["customer_key"] else None,
                    "confirmed": bool(p["confirmed"]),
                } for p in peers
            ],
            "all_confirmed": all(bool(p["confirmed"]) for p in peers),
        }
    shared_confirmed = bool(match and match["all_confirmed"])
    delivery_fee = SHARED_DELIVERY_FEE if shared_confirmed else SOLO_DELIVERY_FEE
    return {
        "id": row["id"],
        "customer_key": row["customer_key"],
        "customer_label": row["customer_label"],
        "restaurant": row["restaurant"],
        "building": row["building"],
        "item_name": row["item_name"],
        "item_price": row["item_price"],
        "sharebite": bool(row["sharebite"]),
        "created_at": row["created_at"],
        "match": match,
        "confirmed": bool(row["confirmed"]),
        "status": row["status"],
        "delivery_fee": delivery_fee,
        "total": row["item_price"] + delivery_fee,
        "saved": SOLO_DELIVERY_FEE - delivery_fee if shared_confirmed else 0,
        "shared_confirmed": shared_confirmed,
    }


@app.get("/health")
def health():
    return {"ok": True, "service": "ShareBite Demo API"}


@app.get("/api/orders")
def list_orders():
    with connect() as conn:
        rows = conn.execute("SELECT * FROM orders ORDER BY created_at DESC").fetchall()
        return [order_view(r, conn) for r in rows]


@app.get("/api/orders/current/{customer_key}")
def current_order(customer_key: str):
    if customer_key not in ("A", "B"):
        raise HTTPException(400, "Customer must be A or B")
    with connect() as conn:
        row = conn.execute("SELECT * FROM orders WHERE customer_key=? ORDER BY created_at DESC LIMIT 1", (customer_key,)).fetchone()
        return order_view(row, conn) if row else None


@app.post("/api/orders")
def create_order(payload: OrderCreate):
    now = datetime.now(timezone.utc).isoformat()
    order_id = str(uuid4())
    label = "Customer A" if payload.customer_key == "A" else "Customer B"
    with connect() as conn:
        # Serialize new searches. If this customer already has an order in a
        # match, remove both sides of that old demo match so the other panel
        # cannot remain stuck with an orphaned invitation.
        conn.execute("BEGIN IMMEDIATE")
        previous = conn.execute(
            "SELECT match_id FROM orders WHERE customer_key=? ORDER BY created_at DESC LIMIT 1",
            (payload.customer_key,)
        ).fetchone()
        if previous and previous["match_id"]:
            conn.execute("DELETE FROM orders WHERE match_id=?", (previous["match_id"],))
        else:
            conn.execute("DELETE FROM orders WHERE customer_key=?", (payload.customer_key,))
        conn.execute("""
            INSERT INTO orders (id, customer_key, customer_label, restaurant, building, item_name, item_price, sharebite, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (order_id, payload.customer_key, label, payload.restaurant, payload.building,
              payload.item_name, payload.item_price, int(payload.sharebite), now))
        new_order = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        maybe_match(conn, new_order)
        conn.commit()
        row = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        return order_view(row, conn)


@app.post("/api/orders/{order_id}/confirm")
def confirm_order(order_id: str, payload: ConfirmRequest):
    # Serialize confirmation writes so two users clicking at nearly the same time
    # cannot observe stale confirmation state.
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if not row or row["customer_key"] != payload.customer_key:
            raise HTTPException(404, "Order not found for this customer")
        if not row["match_id"]:
            raise HTTPException(409, "There is no active delivery match to confirm")
        match_id = row["match_id"]
        peers = conn.execute("SELECT * FROM orders WHERE match_id=?", (match_id,)).fetchall()
        if len(peers) != 2:
            raise HTTPException(409, "This match is incomplete; search for a new buddy")
        if any(p["status"] == "declined" for p in peers):
            raise HTTPException(409, "This shared delivery was declined")

        # Only the customer making this request is marked accepted.
        conn.execute("UPDATE orders SET confirmed=1 WHERE id=?", (order_id,))
        peers_after = conn.execute("SELECT * FROM orders WHERE match_id=?", (match_id,)).fetchall()
        if all(bool(p["confirmed"]) for p in peers_after):
            conn.execute("UPDATE orders SET status='confirmed' WHERE match_id=?", (match_id,))
        else:
            conn.execute("UPDATE orders SET status='awaiting_confirmations' WHERE match_id=? AND status!='declined'", (match_id,))
        conn.commit()
        updated = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        return order_view(updated, conn)


@app.post("/api/orders/{order_id}/decline")
def decline_order(order_id: str, payload: ConfirmRequest):
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if not row or row["customer_key"] != payload.customer_key:
            raise HTTPException(404, "Order not found for this customer")
        match_id = row["match_id"]
        if not match_id:
            raise HTTPException(409, "There is no active delivery match to decline")
        # Keep the match record visible to both users, but cancel the discount.
        conn.execute("UPDATE orders SET confirmed=0, status='declined' WHERE match_id=?", (match_id,))
        conn.commit()
        updated = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        return order_view(updated, conn)


@app.post("/api/orders/{order_id}/status")
def update_status(order_id: str, payload: StatusRequest):
    allowed = ["confirmed", "preparing", "picked_up", "on_the_way", "delivered"]
    if payload.status not in allowed:
        raise HTTPException(400, f"Status must be one of: {', '.join(allowed)}")
    with connect() as conn:
        row = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Order not found")
        if not row["match_id"]:
            raise HTTPException(409, "A matched order is required for the delivery simulation")
        conn.execute("UPDATE orders SET status=? WHERE match_id=?", (payload.status, row["match_id"]))
        conn.commit()
        updated = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        return order_view(updated, conn)


@app.delete("/api/demo/reset")
def reset_demo():
    with connect() as conn:
        conn.execute("DELETE FROM orders")
        conn.commit()
    return {"ok": True, "message": "Demo orders cleared"}

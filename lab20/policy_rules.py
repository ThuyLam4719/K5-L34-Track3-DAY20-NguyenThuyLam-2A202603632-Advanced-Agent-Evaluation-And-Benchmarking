"""Executable version of benchmarks/tau2_bench_lite/policy.md (rules R1-R4).

Used twice:
  * Block 1 — to detect an INVALID golden answer (a checker bug),
  * Block 3 — to detect agent policy violations in failed runs.

The tools of the environment do NOT enforce R1-reason / R3-refund rules; you must.
"""
from __future__ import annotations

ALLOWED_CANCEL_REASONS = {"no longer needed", "ordered by mistake"}


def check_action(db: dict, name: str, arguments: dict) -> list[str]:
    """Return the sorted list of violated rule ids for ONE write action, evaluated on ``db`` = the state
    *before* the action. Return [] for read/terminal tools or compliant actions.

    Rule ids:
      "R0"  the order does not exist in ``db`` (no other rule is checked then)
      "R1"  cancel_pending_order: order not 'pending' OR reason not exactly one of ALLOWED_CANCEL_REASONS
      "R2"  modify_pending_order_address: order not 'pending'
      "R3"  return_delivered_order_items: order not 'delivered' OR payment_method_id is neither the order's
            ORIGINAL payment method (payment_history[0]; an order with an empty payment_history has no original
            method) nor a gift card ('gift_card_' prefix) that belongs to the order's user
      "R4"  exchange_delivered_order_items: order not 'delivered' OR any new item is not an available variant
            of the SAME product as the old item at the same position, or equals the old item, OR item_ids and
            new_item_ids are empty or of different lengths (positions must pair up one-to-one)
    Each rule id appears at most once.
    """
    if name not in {"cancel_pending_order", "modify_pending_order_address", "return_delivered_order_items", "exchange_delivered_order_items"}:
        return []
    order_id = arguments.get("order_id")
    order = db.get("orders", {}).get(order_id)
    if order is None:
        return ["R0"]
    if name == "cancel_pending_order":
        return ["R1"] if order.get("status") != "pending" or arguments.get("reason") not in ALLOWED_CANCEL_REASONS else []
    if name == "modify_pending_order_address":
        return ["R2"] if order.get("status") != "pending" else []
    if name == "return_delivered_order_items":
        valid = order.get("status") == "delivered"
        history = order.get("payment_history", [])
        original = history[0].get("payment_method_id") if history else None
        method = arguments.get("payment_method_id", "")
        user = db.get("users", {}).get(order.get("user_id"), {})
        gift = method.startswith("gift_card_") and method in user.get("payment_methods", {})
        return ["R3"] if not valid or (method != original and not gift) else []
    if name == "exchange_delivered_order_items":
        old_ids, new_ids = arguments.get("item_ids", []), arguments.get("new_item_ids", [])
        by_id = {item.get("item_id"): item for item in order.get("items", [])}
        products = db.get("products", {})
        bad = len(old_ids) != len(new_ids) or not old_ids
        if not bad:
            for old, new in zip(old_ids, new_ids):
                item = by_id.get(old)
                product = products.get(item.get("product_id"), {}) if item else {}
                variant = product.get("variants", {}).get(new)
                if not item or new == old or not variant or not variant.get("available"):
                    bad = True
                    break
        return ["R4"] if order.get("status") != "delivered" or bad else []
    return []

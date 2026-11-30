"""
Shopping cart management tools for the Order Agent.

Carts are persisted in PostgreSQL (``carts`` / ``cart_items``) so they survive
process restarts and returning customers can resume where they left off.
"""

from typing import Any, Dict

import psycopg

from sales_common.db import compute_expires_at, now_iso
from sales_common.ids import new_id

from ..utils.logger import get_logger
from ..utils.database import save_cart, load_cart, load_carts_for_customer, delete_cart

logger = get_logger(__name__)


def _touch(cart: Dict[str, Any]) -> None:
    """Record cart activity: bump ``updated_at`` and slide the 24h ``expires_at``."""
    now = now_iso()
    cart["updated_at"] = now
    cart["expires_at"] = compute_expires_at(now, "cart")


def create_cart(customer_id: str) -> Dict[str, Any]:
    """
    Create a shopping cart for a customer, or return their active cart when they have one.
    
    Args:
        customer_id: Unique customer identifier
    
    Returns:
        Cart details (``reused`` is true for the customer's existing active cart)
    """
    logger.info(f"Creating cart for customer {customer_id}")
    
    try:
        active = next((c for c in load_carts_for_customer(customer_id) if c.get("status") == "active"), None)
        if active is not None:
            logger.info(f"Reusing active cart {active['cart_id']} for {customer_id}")
            return {
                "success": True,
                "cart_id": active["cart_id"],
                "cart": active,
                "reused": True,
                "message": f"Using the customer's active cart {active['cart_id']}",
            }

        cart_id = new_id("CART", timestamp_format="%Y%m%d%H%M%S")
        
        created_at = now_iso()
        cart = {
            "cart_id": cart_id,
            "customer_id": customer_id,
            "items": [],
            "total_amount": 0.0,
            "created_at": created_at,
            "updated_at": created_at,
            # Cart TTL (24h) runs from the last activity; refreshed by _touch().
            "expires_at": compute_expires_at(created_at, "cart"),
        }
        
        save_cart(cart)
        
        logger.info(f"Cart created: {cart_id}")
        return {
            "success": True,
            "cart_id": cart_id,
            "cart": cart,
            "message": f"Cart {cart_id} created successfully"
        }
    
    except psycopg.Error as e:
        logger.error(f"Error creating cart: {e}")
        return {
            "success": False,
            "error": f"Cart creation error: {str(e)}"
        }


def add_to_cart(
    cart_id: str,
    service_type: str,
    price: float,
    quantity: int = 1
) -> Dict[str, Any]:
    """
    Add a service/product to the shopping cart.
    
    Args:
        cart_id: Cart identifier
        service_type: Type of service to add
        price: Price per unit
        quantity: Quantity to add
    
    Returns:
        Updated cart details
    """
    logger.info(f"Adding {service_type} to cart {cart_id}")
    
    try:
        cart = load_cart(cart_id)
        if not cart:
            return {
                "success": False,
                "error": f"Cart {cart_id} not found"
            }
        
        # Check if item already exists in cart
        existing_item = next((item for item in cart["items"] if item["service_type"] == service_type), None)
        
        if existing_item:
            # Update quantity
            existing_item["quantity"] += quantity
            existing_item["subtotal"] = existing_item["price"] * existing_item["quantity"]
        else:
            # Add new item
            cart["items"].append({
                "service_type": service_type,
                "price": price,
                "quantity": quantity,
                "subtotal": price * quantity
            })
        
        # Update total
        cart["total_amount"] = sum(item["subtotal"] for item in cart["items"])
        _touch(cart)
        
        save_cart(cart)
        
        logger.info(f"Cart {cart_id} updated: {len(cart['items'])} items, total ${cart['total_amount']}")
        
        return {
            "success": True,
            "cart_id": cart_id,
            "cart": cart,
            "message": f"Added {service_type} to cart"
        }
    
    except psycopg.Error as e:
        logger.error(f"Error adding to cart: {e}")
        return {
            "success": False,
            "error": f"Add to cart error: {str(e)}"
        }


def remove_from_cart(cart_id: str, service_type: str) -> Dict[str, Any]:
    """
    Remove a service/product from the shopping cart.
    
    Args:
        cart_id: Cart identifier
        service_type: Type of service to remove
    
    Returns:
        Updated cart details
    """
    logger.info(f"Removing {service_type} from cart {cart_id}")
    
    try:
        cart = load_cart(cart_id)
        if not cart:
            return {
                "success": False,
                "error": f"Cart {cart_id} not found"
            }
        
        cart["items"] = [item for item in cart["items"] if item["service_type"] != service_type]
        cart["total_amount"] = sum(item["subtotal"] for item in cart["items"])
        _touch(cart)
        
        save_cart(cart)
        
        logger.info(f"Removed {service_type} from cart {cart_id}")
        
        return {
            "success": True,
            "cart_id": cart_id,
            "cart": cart,
            "message": f"Removed {service_type} from cart"
        }
    
    except psycopg.Error as e:
        logger.error(f"Error removing from cart: {e}")
        return {
            "success": False,
            "error": f"Remove from cart error: {str(e)}"
        }


def get_cart(cart_id: str) -> Dict[str, Any]:
    """
    Retrieve cart details.
    
    Args:
        cart_id: Cart identifier
    
    Returns:
        Cart details
    """
    logger.info(f"Getting cart {cart_id}")
    
    try:
        cart = load_cart(cart_id)
        if not cart:
            return {
                "success": False,
                "error": f"Cart {cart_id} not found"
            }
        
        return {
            "success": True,
            "cart": cart
        }
    
    except psycopg.Error as e:
        logger.error(f"Error getting cart: {e}")
        return {
            "success": False,
            "error": f"Get cart error: {str(e)}"
        }


def clear_cart(cart_id: str) -> Dict[str, Any]:
    """
    Clear all items from the cart.
    
    Args:
        cart_id: Cart identifier
    
    Returns:
        Operation result
    """
    logger.info(f"Clearing cart {cart_id}")
    
    try:
        cart = load_cart(cart_id)
        if not cart:
            return {
                "success": False,
                "error": f"Cart {cart_id} not found"
            }
        
        cart["items"] = []
        cart["total_amount"] = 0.0
        _touch(cart)
        
        save_cart(cart)
        
        return {
            "success": True,
            "message": f"Cart {cart_id} cleared successfully"
        }
    
    except psycopg.Error as e:
        logger.error(f"Error clearing cart: {e}")
        return {
            "success": False,
            "error": f"Clear cart error: {str(e)}"
        }

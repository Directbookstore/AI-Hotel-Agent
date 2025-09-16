from typing import Dict, Any, List
import uuid
from datetime import date

# In-memory PMS
_DB = {
    "rooms": [
        {"type":"Standard","price":120,"currency":"USD","count":5},
        {"type":"Deluxe","price":160,"currency":"USD","count":3},
        {"type":"Suite","price":250,"currency":"USD","count":2},
    ],
    "bookings": {}  # confirmation_code -> record
}

def check_availability(hotel_id: str, check_in: str, check_out: str, guests: int) -> Dict[str, Any]:
    # A very naive availability: always available if dates are valid and guests > 0
    if guests <= 0:
        return {"available": False, "reason":"Guests must be at least 1"}
    return {"available": True, "rooms": _DB["rooms"]}

def make_reservation(hotel_id: str, check_in: str, check_out: str, guests: int, room_type: str, guest_name: str, phone: str) -> Dict[str, Any]:
    code = str(uuid.uuid4())[:8].upper()
    record = {
        "hotel_id": hotel_id,
        "check_in": check_in,
        "check_out": check_out,
        "guests": guests,
        "room_type": room_type,
        "guest_name": guest_name,
        "phone": phone,
        "status": "CONFIRMED"
    }
    _DB["bookings"][code] = record
    return {"confirmation_code": code, "reservation": record}

def modify_reservation(confirmation_code: str, new_check_in: str = None, new_check_out: str = None, new_room_type: str = None) -> Dict[str, Any]:
    rec = _DB["bookings"].get(confirmation_code)
    if not rec:
        return {"ok": False, "reason":"Not found"}
    if new_check_in: rec["check_in"] = new_check_in
    if new_check_out: rec["check_out"] = new_check_out
    if new_room_type: rec["room_type"] = new_room_type
    return {"ok": True, "reservation": rec}

def cancel_reservation(confirmation_code: str) -> Dict[str, Any]:
    rec = _DB["bookings"].get(confirmation_code)
    if not rec:
        return {"ok": False, "reason":"Not found"}
    rec["status"] = "CANCELLED"
    return {"ok": True, "reservation": rec}

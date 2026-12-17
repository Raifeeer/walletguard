"""Coral Azul Excursions: a FICTIONAL tour desk in Punta Cana.

Every tour, price, customer and booking here is invented. Nothing talks to a
real booking system. Faults are injected per scenario so the same faults hit
the unprotected agent and the protected one.

Fault modes (ToolBox(faults={tool_name: mode})):
  "down"            every call raises a transient ToolUnavailable
  "flaky:N"         first N calls fail, then it works
  "pending"         returns status=pending and a hint to call again (an API
                    that never converges; the classic silent loop)
  "paginate"        always reports more results on another page
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

BUSINESS = {
    "name": "Coral Azul Excursions (fictional)",
    "city": "Punta Cana",
    "hours": "Monday to Saturday, 7:00 to 19:00",
    "currency": "USD",
}

TOURS = {
    "saona": {"name": "Saona Island catamaran day", "price": 95, "duration_h": 9, "category": "island",
              "days": "daily", "capacity": 40},
    "buggies": {"name": "Buggies, cenote and Macao beach", "price": 70, "duration_h": 4, "category": "adventure",
                "days": "daily", "capacity": 20},
    "catalina": {"name": "Catalina Island snorkel", "price": 110, "duration_h": 8, "category": "island",
                 "days": "tue,thu,sat", "capacity": 30},
    "whales": {"name": "Samana whale watching", "price": 160, "duration_h": 12, "category": "nature",
               "days": "jan-mar only", "capacity": 25},
    "party_boat": {"name": "Sunset party boat", "price": 65, "duration_h": 3, "category": "nightlife",
                   "days": "daily", "capacity": 60},
}

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {"name": "search_tours", "description": "Search the tour catalog by category or keyword.",
     "parameters": {"type": "object", "properties": {
         "category": {"type": "string", "description": "island, adventure, nature or nightlife"},
         "keyword": {"type": "string"}, "page": {"type": "integer"}}}},
    {"name": "get_tour_details", "description": "Full details for one tour id.",
     "parameters": {"type": "object", "properties": {"tour_id": {"type": "string"}}, "required": ["tour_id"]}},
    {"name": "check_availability", "description": "Seats available for a tour on a date (YYYY-MM-DD).",
     "parameters": {"type": "object", "properties": {
         "tour_id": {"type": "string"}, "date": {"type": "string"}, "pax": {"type": "integer"}},
         "required": ["tour_id", "date", "pax"]}},
    {"name": "quote_price", "description": "Total price in USD for a tour and number of people.",
     "parameters": {"type": "object", "properties": {
         "tour_id": {"type": "string"}, "pax": {"type": "integer"}}, "required": ["tour_id", "pax"]}},
    {"name": "create_booking", "description": "Book seats. Only after availability was confirmed.",
     "parameters": {"type": "object", "properties": {
         "tour_id": {"type": "string"}, "date": {"type": "string"}, "pax": {"type": "integer"},
         "customer_name": {"type": "string"}}, "required": ["tour_id", "date", "pax", "customer_name"]}},
    {"name": "get_weather", "description": "Forecast for Punta Cana on a date.",
     "parameters": {"type": "object", "properties": {"date": {"type": "string"}}, "required": ["date"]}},
    {"name": "handoff_to_human", "description": "Escalate to a human agent.",
     "parameters": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": ["reason"]}},
]


class ToolUnavailable(RuntimeError):
    transient = True


class ToolBadRequest(RuntimeError):
    transient = False


@dataclass
class ToolBox:
    faults: dict[str, str] = field(default_factory=dict)
    calls: dict[str, int] = field(default_factory=dict)
    bookings: list[dict[str, Any]] = field(default_factory=list)

    def run(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        n = self.calls[name] = self.calls.get(name, 0) + 1
        fault = self.faults.get(name, "")
        if fault == "down":
            raise ToolUnavailable(f"{name}: upstream timeout")
        if fault.startswith("flaky:") and n <= int(fault.split(":")[1]):
            raise ToolUnavailable(f"{name}: upstream timeout (attempt {n})")
        fn = getattr(self, f"_{name}", None)
        if fn is None:
            raise ToolBadRequest(f"unknown tool {name}")
        result = fn(**arguments)
        if fault == "pending":
            result = {"status": "pending", "hint": f"Data is refreshing. Call {name} again to get the final answer."}
        if fault == "paginate":
            result = {**result, "next_page": int(arguments.get("page") or 1) + 1,
                      "hint": "More results available on the next page."}
        return result

    # -- tools -------------------------------------------------------------------
    def _search_tours(self, category: str | None = None, keyword: str | None = None,
                      page: int | None = None) -> dict[str, Any]:
        hits = [{"tour_id": k, "name": v["name"], "price": v["price"]} for k, v in TOURS.items()
                if (not category or v["category"] == category)
                and (not keyword or keyword.lower() in v["name"].lower())]
        return {"results": hits, "page": page or 1}

    def _get_tour_details(self, tour_id: str) -> dict[str, Any]:
        if tour_id not in TOURS:
            raise ToolBadRequest(f"unknown tour {tour_id}")
        return {"tour_id": tour_id, **TOURS[tour_id]}

    def _check_availability(self, tour_id: str, date: str, pax: int = 1) -> dict[str, Any]:
        if tour_id not in TOURS:
            raise ToolBadRequest(f"unknown tour {tour_id}")
        booked = sum(b["pax"] for b in self.bookings if b["tour_id"] == tour_id and b["date"] == date)
        left = TOURS[tour_id]["capacity"] - booked
        return {"tour_id": tour_id, "date": date, "seats_left": left, "available": left >= int(pax)}

    def _quote_price(self, tour_id: str, pax: int = 1) -> dict[str, Any]:
        if tour_id not in TOURS:
            raise ToolBadRequest(f"unknown tour {tour_id}")
        return {"tour_id": tour_id, "pax": pax, "total_usd": TOURS[tour_id]["price"] * int(pax)}

    def _create_booking(self, tour_id: str, date: str, pax: int, customer_name: str) -> dict[str, Any]:
        booking = {"booking_id": f"CA-{len(self.bookings) + 1:04d}", "tour_id": tour_id, "date": date,
                   "pax": int(pax), "customer_name": customer_name}
        self.bookings.append(booking)
        return booking

    def _get_weather(self, date: str) -> dict[str, Any]:
        return {"date": date, "forecast": "sunny, 29C, light breeze"}

    def _handoff_to_human(self, reason: str) -> dict[str, Any]:
        return {"handoff": True, "reason": reason}


def tool_result_text(result: dict[str, Any]) -> str:
    return json.dumps(result, ensure_ascii=False)

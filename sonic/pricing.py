from fastapi import HTTPException

from .equipment import normalized


def active_rates(records, day):
    latest = {}
    for event in records:
        if event.kind != "record_provider_rate":
            continue
        data = event.data
        key = data["category"], normalized(data["provider"]), normalized(data["item"]), normalized(data["unit"])
        latest[key] = event
    return [event for event in latest.values() if event.data["valid_through"] >= day]


def purchase_price(data, records, today):
    if "rate" not in data:
        if not {"item", "unit", "supplier", "quote_reference", "cost_paise"} <= data.keys():
            raise HTTPException(422, "Choose a saved rate or provide the complete manual quote")
        match = next((event for event in active_rates(records, today)
                      if event.data["category"] == "items"
                      and normalized(event.data["provider"]) == normalized(data["supplier"])
                      and normalized(event.data["item"]) == normalized(data["item"])
                      and normalized(event.data["unit"]) == normalized(data["unit"])), None)
        if not match:
            return
        if (data["cost_paise"] != match.data["unit_paise"] * data["quantity"]
                or data["quote_reference"] != match.data["quote_reference"]):
            raise HTTPException(422, "Use the saved provider quote and calculated cost")
        data["rate"] = match.id
        data["unit_paise"] = match.data["unit_paise"]
        return
    quote = next((event for event in active_rates(records, today)
                  if event.id == data["rate"] and event.data["category"] == "items"), None)
    if not quote:
        raise HTTPException(409, "The selected item rate is expired or superseded")
    price = quote.data
    calculated = {"item": price["item"], "unit": price["unit"], "supplier": price["provider"],
                  "quote_reference": price["quote_reference"], "unit_paise": price["unit_paise"],
                  "cost_paise": price["unit_paise"] * data["quantity"]}
    if any(key in data and data[key] != value for key, value in calculated.items()):
        raise HTTPException(422, "The purchase fields do not match the saved quote")
    data.update(calculated)


def meal_price(data, records):
    provider = normalized(data["hotel"])
    quotes = [event for event in active_rates(records, data["day"])
              if event.data["category"] == "food" and normalized(event.data["provider"]) == provider]
    known = any(event.kind == "record_provider_rate" and event.data["category"] == "food"
                and normalized(event.data["provider"]) == provider for event in records)
    if not known:
        return
    prices = {normalized(event.data["item"]): event for event in quotes
              if normalized(event.data["unit"]) == "meal"}
    selections = set(data["selections"])
    lines = []
    for event in records:
        if event.id not in selections:
            continue
        choice = event.data["choice"]
        quote = prices.get(normalized(choice))
        if quote is None:
            raise HTTPException(409, "Save a current meal rate for " + choice)
        quantity = event.data["quantity"]
        lines.append({"item": choice, "quantity": quantity, "rate": quote.id,
                      "unit_paise": quote.data["unit_paise"], "cost_paise": quote.data["unit_paise"] * quantity})
    data.update(price_lines=lines, cost_paise=sum(line["cost_paise"] for line in lines))


def meal_commitment(records):
    cancelled = {event.data["target"] for event in records
                 if event.kind == "update_meal_batch" and event.data["status"] == "cancelled"}
    return sum(event.data.get("cost_paise", 0) for event in records
               if event.kind == "approve_meal_batch" and event.id not in cancelled)

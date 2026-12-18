from decimal import Decimal


class UnknownPlan(Exception):
    """The homepage sent a plan that cannot be charged online."""


PLAN_LABELS = {
    "starter": "Starter",
    "professional": "Professional",
}

INTERVAL_LABELS = {
    "monthly": "Monthly",
    "annual": "Annual",
}

# Annual figures are the amount charged once for the year.
# The homepage shows the discounted monthly equivalent (6,800 and 14,800).
PRICES = {
    ("starter", "monthly"): Decimal("8500.00"),
    ("starter", "annual"): Decimal("81600.00"),
    ("professional", "monthly"): Decimal("18500.00"),
    ("professional", "annual"): Decimal("177600.00"),
}


def price_for(plan, interval):
    try:
        return PRICES[(plan, interval)]
    except KeyError as exc:
        raise UnknownPlan from exc


def minor_units(amount):
    """Paystack charges in the currency subunit. One shilling is 100 units."""
    return int((Decimal(amount) * 100).to_integral_value())

"""Immutable points ledger. Call with the team row already locked, inside a transaction."""
from django.db import transaction
from django.db.models import Sum

from ..models import PointTransaction
from .errors import AuctionError


def post(team, kind, amount, member=None, user=None, note=""):
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("ledger.post must run inside transaction.atomic()")
    new_spent = team.spent_points + amount
    if new_spent < 0 or new_spent > team.initial_budget:
        raise AuctionError(f"{team.name} does not have enough points.", code="insufficient_points")
    team.spent_points = new_spent
    team.save(update_fields=["spent_points"])
    return PointTransaction.objects.create(
        event_id=team.event_id, team=team, member=member, kind=kind, amount=amount, spent_after=new_spent,
        available_after=team.initial_budget - new_spent, note=note[:255],
        created_by=user if (user is not None and getattr(user, "is_authenticated", False)) else None)


def reconcile(team):
    total = PointTransaction.objects.filter(team=team).aggregate(s=Sum("amount"))["s"] or 0
    return total == team.spent_points, total

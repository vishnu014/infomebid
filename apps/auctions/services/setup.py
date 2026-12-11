from django.db import transaction

from ..models import AuctionEvent, Team
from .audit import log
from .engine import distribute_capacity

DEFAULT_THEMES = [
    ("Team Blue", "BLU", "#2F7BFF"), ("Team Red", "RED", "#E11D48"), ("Team Green", "GRN", "#10B981"),
    ("Team Gold", "GLD", "#F59E0B"), ("Team Violet", "VIO", "#8B5CF6"), ("Team Cyan", "CYN", "#06B6D4"),
]


@transaction.atomic
def create_event(name, user=None, team_count=3, expected_members=47, initial_budget=200, premium_threshold=15):
    event = AuctionEvent.objects.create(name=name, initial_budget=initial_budget, premium_threshold=premium_threshold,
                                        created_by=user if user and user.is_authenticated else None)
    for i, cap in enumerate(distribute_capacity(expected_members, team_count)):
        tname, short, color = DEFAULT_THEMES[i % len(DEFAULT_THEMES)]
        Team.objects.create(event=event, name=tname, short_name=short, color=color, capacity=cap,
                            initial_budget=initial_budget, sort_order=i)
    log(event, user, "event.create", f"Auction “{name}” created with {team_count} teams")
    return event

from django.contrib.auth import get_user_model

from apps.accounts.models import UserProfile
from apps.auctions.models import Member
from apps.auctions.services.setup import create_event

PASSWORD = "S3cure-pass!"


def make_admin(username="boss"):
    User = get_user_model()
    user = User.objects.filter(username=username).first() or User.objects.create_user(username, password=PASSWORD)
    UserProfile.objects.filter(user=user).update(role="admin")
    user.refresh_from_db()
    return user


def make_auction(members=47, admin=None, **kw):
    admin = admin or make_admin()
    event = create_event(kw.pop("name", "Test Auction"), admin, expected_members=members, **kw)
    for i in range(1, members + 1):
        Member.objects.create(event=event, member_code=f"M{i:03d}", full_name=f"Member {i}", member_number=i)
    return event, admin, list(event.teams.all())


def m(event, n):
    return Member.objects.get(event=event, member_code=f"M{n:03d}")

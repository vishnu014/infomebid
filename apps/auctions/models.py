"""
TeamBid data model – admin-driven auction.

Flow: the administrator puts a member on screen, the captains agree a price out loud,
and the administrator records the price and the team.

* price <  premium threshold → member joins the team, points are deducted.
* price >= premium threshold → member is held in the Premium section (nothing deducted)
  and is put on screen again later, then assigned at the final agreed price.

``Team.spent_points`` is a cache that is only changed together with an immutable
``PointTransaction`` row inside the same database transaction.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.utils import timezone
from django.utils.text import slugify

HEX_COLOR = RegexValidator(r"^#[0-9a-fA-F]{6}$", "Use a hex colour such as #2F7BFF.")


def team_logo_path(instance, filename):
    return f"teams/{instance.event_id}/{filename}"


def captain_photo_path(instance, filename):
    return f"captains/{instance.event_id}/{filename}"


def member_photo_path(instance, filename):
    return f"members/{instance.event_id}/{filename}"


class AuctionEvent(models.Model):
    name = models.CharField(max_length=150)
    slug = models.SlugField(max_length=170, unique=True)
    initial_budget = models.PositiveIntegerField(default=200, validators=[MinValueValidator(1)])
    min_price = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)],
                                            help_text="Lowest price a member can be assigned for.")
    premium_threshold = models.PositiveIntegerField(
        default=15, validators=[MinValueValidator(1)],
        help_text="An agreed price at or above this moves the member to the Premium section.")
    reserve_for_slots = models.BooleanField(
        default=True, help_text="A team must keep enough points to fill its remaining slots at the minimum price.")
    on_screen = models.ForeignKey("Member", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    on_screen_since = models.DateTimeField(null=True, blank=True)
    published = models.BooleanField(default=False, help_text="Final teams are shown on the live screen.")
    published_at = models.DateTimeField(null=True, blank=True)
    state_version = models.PositiveBigIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name)[:150] or "auction"
            slug, n = base, 2
            while AuctionEvent.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug, n = f"{base}-{n}", n + 1
            self.slug = slug
        super().save(*args, **kwargs)


class Team(models.Model):
    event = models.ForeignKey(AuctionEvent, on_delete=models.CASCADE, related_name="teams")
    name = models.CharField(max_length=80)
    short_name = models.CharField(max_length=12, blank=True)
    color = models.CharField(max_length=7, validators=[HEX_COLOR], default="#2F7BFF")
    logo = models.ImageField(upload_to=team_logo_path, blank=True)
    captain_name = models.CharField(max_length=120, blank=True)
    captain_photo = models.ImageField(upload_to=captain_photo_path, blank=True)
    capacity = models.PositiveSmallIntegerField(default=16, help_text="Members this team can take (captain not included).")
    initial_budget = models.PositiveIntegerField(default=200)
    spent_points = models.PositiveIntegerField(default=0)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "id"]
        constraints = [models.UniqueConstraint(fields=["event", "name"], name="uniq_team_name_per_event")]

    def __str__(self):
        return self.name

    @property
    def available_points(self):
        return self.initial_budget - self.spent_points


class Member(models.Model):
    class Status(models.TextChoices):
        POOL = "pool", "Waiting"
        PREMIUM = "premium", "Premium (held)"
        SOLD = "sold", "Assigned"

    event = models.ForeignKey(AuctionEvent, on_delete=models.CASCADE, related_name="members")
    member_code = models.CharField("Member ID", max_length=32,
                                   validators=[RegexValidator(r"^[A-Za-z0-9_\-]+$", "Letters, digits, - and _ only.")])
    full_name = models.CharField(max_length=120)
    photo = models.ImageField(upload_to=member_photo_path, blank=True)
    photo_filename = models.CharField(max_length=200, blank=True)
    member_number = models.PositiveIntegerField(null=True, blank=True)
    category = models.CharField(max_length=80, blank=True)
    skill = models.CharField(max_length=80, blank=True)
    description = models.TextField(blank=True)
    base_price = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.POOL, db_index=True)
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL, related_name="members")
    price = models.PositiveIntegerField(null=True, blank=True, help_text="Final points paid.")
    premium_price = models.PositiveIntegerField(null=True, blank=True,
                                                help_text="Price agreed in the main round that made them premium.")
    is_premium = models.BooleanField(default=False)
    shuffled = models.BooleanField(default=False, help_text="Placed by the random team shuffle (no price).")
    premium_at = models.DateTimeField(null=True, blank=True)
    assigned_at = models.DateTimeField(null=True, blank=True)
    times_shown = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["member_number", "member_code"]
        constraints = [models.UniqueConstraint(fields=["event", "member_code"], name="uniq_member_code_per_event")]
        indexes = [models.Index(fields=["event", "status"])]

    def __str__(self):
        return f"{self.member_code} · {self.full_name}"

    @property
    def initials(self):
        return ("".join(p[0] for p in self.full_name.split()[:2]) or "?").upper()


class ImmutableQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Point transactions are immutable.")

    def delete(self):
        raise ValidationError("Point transactions are immutable.")

    def _purge_for_reset(self):
        """Only used by the password-confirmed, audited auction reset."""
        return super().delete()


class PointTransaction(models.Model):
    class Kind(models.TextChoices):
        SPEND = "spend", "Member assigned"
        REFUND = "refund", "Undo / refund"

    event = models.ForeignKey(AuctionEvent, on_delete=models.CASCADE, related_name="transactions")
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="transactions")
    member = models.ForeignKey(Member, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    kind = models.CharField(max_length=8, choices=Kind.choices)
    amount = models.IntegerField(help_text="Points deducted (negative for a refund).")
    spent_after = models.IntegerField()
    available_after = models.IntegerField()
    note = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    objects = ImmutableQuerySet.as_manager()

    class Meta:
        ordering = ["created_at", "id"]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Point transactions are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Point transactions are immutable.")


class ActionLog(models.Model):
    """Undo stack + audit trail of every administrative action."""

    event = models.ForeignKey(AuctionEvent, null=True, blank=True, on_delete=models.SET_NULL, related_name="actions")
    event_name = models.CharField(max_length=150, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="+")
    action = models.CharField(max_length=40, db_index=True)
    member = models.ForeignKey(Member, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    amount = models.IntegerField(null=True, blank=True)
    message = models.CharField(max_length=255, blank=True)
    details = models.JSONField(default=dict, blank=True)
    undone = models.BooleanField(default=False)
    ip_address = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.created_at:%H:%M:%S} {self.action}"

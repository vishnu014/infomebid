"""
Demo data: one auction, 3 teams with captains and logos, 47 members with avatars.

    python manage.py seed_demo           # create / recreate the demo auction
    python manage.py seed_demo --reset   # clear the demo auction's assignments only
"""
import random

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import UserProfile
from apps.auctions.models import AuctionEvent, Member
from apps.auctions.services import engine
from apps.auctions.services.setup import create_event
from apps.members.services.images import generate_avatar, generate_logo

DEMO = "TeamBid Premier League 2026"
FIRST = ["Aarav", "Vihaan", "Aditya", "Arjun", "Sai", "Reyansh", "Krishna", "Ishaan", "Rohan", "Kabir", "Ananya",
         "Diya", "Saanvi", "Aadhya", "Myra", "Kiara", "Meera", "Riya", "Tara", "Zara", "Nikhil", "Pranav", "Rahul",
         "Siddharth", "Varun", "Neha", "Pooja", "Kavya", "Isha", "Nisha", "Dev", "Karan", "Manav", "Yash", "Om",
         "Lakshmi", "Priya", "Sneha", "Tanvi", "Uma", "Harsh", "Gaurav", "Akash", "Farhan", "Imran", "Leela", "Ritu"]
LAST = ["Sharma", "Verma", "Iyer", "Nair", "Reddy", "Patel", "Mehta", "Kapoor", "Rao", "Menon", "Gupta", "Joshi",
        "Pillai", "Das", "Singh", "Khan", "Bose", "Chopra", "Kulkarni", "Shetty"]
CATEGORIES = ["Engineering", "Design", "Marketing", "Finance", "Operations", "Sales", "HR", "Product"]
SKILLS = ["Batter", "Bowler", "All-rounder", "Wicket-keeper", "Fielder"]
PALETTE = ["#2F7BFF", "#E11D48", "#10B981", "#F59E0B", "#8B5CF6", "#06B6D4", "#EC4899", "#F97316", "#6366F1"]
CAPTAINS = ["Vikram Rathore", "Ayesha Siddiqui", "Rajesh Kumar"]


class Command(BaseCommand):
    help = "Create demo auction data (development only)."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true")
        parser.add_argument("--force", action="store_true")

    def handle(self, *args, **opts):
        if not settings.DEBUG and not opts["force"]:
            raise CommandError("seed_demo creates a well-known admin password; refusing with DEBUG=False.")
        User = get_user_model()
        if opts["reset"]:
            event = AuctionEvent.objects.filter(name=DEMO).first()
            if not event:
                raise CommandError("No demo auction – run seed_demo first.")
            engine.reset(event.id, User.objects.filter(username="admin").first())
            self.stdout.write(self.style.SUCCESS("Demo auction reset."))
            return
        rng = random.Random(2026)
        with transaction.atomic():
            AuctionEvent.objects.filter(name=DEMO).delete()
            admin = User.objects.filter(username="admin").first()
            if not admin:
                admin = User.objects.create_superuser("admin", "admin@example.com", "admin12345")
                self.stdout.write("Created development admin: admin / admin12345 (change it before real use)")
            UserProfile.objects.update_or_create(user=admin, defaults={"role": "admin"})
            event = create_event(DEMO, admin)
            for team, cap in zip(event.teams.all(), CAPTAINS):
                team.captain_name = cap
                team.logo.save(f"{team.short_name.lower()}.png", ContentFile(generate_logo(team.short_name, team.color)),
                               save=False)
                team.captain_photo.save(f"cap_{team.short_name.lower()}.jpg",
                                        ContentFile(generate_avatar("".join(p[0] for p in cap.split()), team.color)),
                                        save=False)
                team.save()
            used = set()
            for i in range(1, 48):
                while True:
                    name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
                    if name not in used:
                        used.add(name)
                        break
                code = f"MEM{i:03d}"
                m = Member(event=event, member_code=code, full_name=name, member_number=i,
                           category=rng.choice(CATEGORIES), skill=rng.choice(SKILLS), photo_filename=f"{code}.jpg")
                m.photo.save(f"{code}.jpg", ContentFile(generate_avatar("".join(p[0] for p in name.split()),
                                                                        rng.choice(PALETTE))), save=False)
                m.save()
        self.stdout.write(self.style.SUCCESS(f"Demo auction '{DEMO}' ready with 47 members."))
        self.stdout.write(f"Portal: /portal/   Live screen: /live/{event.slug}/")

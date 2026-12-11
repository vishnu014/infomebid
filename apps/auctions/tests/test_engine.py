"""Business rules of the admin-driven auction."""
import threading

from django.core.exceptions import ValidationError
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase

from apps.auctions.models import ActionLog, Member, PointTransaction, Team
from apps.auctions.services import engine, ledger, state
from apps.auctions.services.errors import AuctionError

from .helpers import m, make_auction


def pts(team):
    team.refresh_from_db()
    return team.available_points, team.spent_points


class SetupTests(TestCase):
    def test_defaults(self):
        event, admin, teams = make_auction()
        self.assertEqual([t.capacity for t in teams], [16, 16, 15])
        self.assertEqual([t.available_points for t in teams], [200, 200, 200])
        self.assertEqual(event.premium_threshold, 15)

    def test_distribute_capacity(self):
        self.assertEqual(engine.distribute_capacity(47, 3), [16, 16, 15])
        self.assertEqual(engine.distribute_capacity(47, 3, 0), [15, 16, 16])


class AssignTests(TestCase):
    def setUp(self):
        self.event, self.admin, self.teams = make_auction()
        self.blue, self.red, self.green = self.teams

    def test_show_member_puts_on_screen(self):
        member = engine.show_member(self.event.id, self.admin, member_id=m(self.event, 3).id)
        self.event.refresh_from_db()
        self.assertEqual(self.event.on_screen_id, member.id)
        nxt = engine.show_member(self.event.id, self.admin)  # next = lowest number in pool
        self.assertEqual(nxt.member_code, "M001")
        rnd = engine.show_member(self.event.id, self.admin, randomize=True)
        self.assertEqual(rnd.status, "pool")

    def test_price_below_threshold_assigns_and_deducts(self):
        mem = m(self.event, 1)
        engine.show_member(self.event.id, self.admin, member_id=mem.id)
        result, mem = engine.assign(self.event.id, self.admin, mem.id, self.blue.id, 12)
        self.assertEqual(result, "assigned")
        self.assertEqual((mem.status, mem.team_id, mem.price), ("sold", self.blue.id, 12))
        self.assertEqual(pts(self.blue), (188, 12))
        self.event.refresh_from_db()
        self.assertIsNone(self.event.on_screen_id)  # screen cleared for the next member
        self.assertTrue(ledger.reconcile(self.blue)[0])

    def test_price_at_threshold_goes_to_premium_without_deduction(self):
        mem = m(self.event, 2)
        result, mem = engine.assign(self.event.id, self.admin, mem.id, self.blue.id, 15)
        self.assertEqual(result, "premium")
        self.assertEqual((mem.status, mem.premium_price, mem.team_id), ("premium", 15, None))
        self.assertEqual(pts(self.blue), (200, 0))
        self.assertFalse(PointTransaction.objects.exists())

    def test_price_14_is_normal(self):
        result, _ = engine.assign(self.event.id, self.admin, m(self.event, 2).id, self.red.id, 14)
        self.assertEqual(result, "assigned")

    def test_premium_round_assigns_at_final_price(self):
        mem = m(self.event, 4)
        engine.assign(self.event.id, self.admin, mem.id, None, 20)
        engine.show_member(self.event.id, self.admin, premium_round=True)
        result, mem = engine.assign(self.event.id, self.admin, mem.id, self.green.id, 32)
        self.assertEqual(result, "assigned")
        self.assertTrue(mem.is_premium)
        self.assertEqual((mem.price, mem.premium_price), (32, 20))
        self.assertEqual(pts(self.green), (168, 32))

    def test_premium_members_any_team_no_limit(self):
        for n in (5, 6, 7):
            engine.assign(self.event.id, self.admin, m(self.event, n).id, None, 18)
        for n in (5, 6, 7):
            engine.assign(self.event.id, self.admin, m(self.event, n).id, self.blue.id, 16)
        self.assertEqual(Member.objects.filter(team=self.blue, is_premium=True).count(), 3)

    def test_premium_round_can_use_low_price(self):
        mem = m(self.event, 8)
        engine.assign(self.event.id, self.admin, mem.id, None, 15)
        result, mem = engine.assign(self.event.id, self.admin, mem.id, self.red.id, 10)
        self.assertEqual((result, mem.price), ("assigned", 10))

    def test_team_required_and_price_validated(self):
        with self.assertRaises(AuctionError):
            engine.assign(self.event.id, self.admin, m(self.event, 1).id, None, 5)
        for bad in ("", "abc", 0, -3):
            with self.assertRaises(AuctionError):
                engine.assign(self.event.id, self.admin, m(self.event, 1).id, self.blue.id, bad)

    def test_budget_keeps_points_for_remaining_slots(self):
        # 16 slots → must keep 15 for the others → max 185 for one member
        self.assertEqual(engine.max_price(self.blue, self.event), 185)
        mem = m(self.event, 9)
        engine.assign(self.event.id, self.admin, mem.id, None, 190)  # premium hold first
        with self.assertRaises(AuctionError) as cm:
            engine.assign(self.event.id, self.admin, mem.id, self.blue.id, 190)
        self.assertEqual(cm.exception.code, "insufficient_points")
        engine.assign(self.event.id, self.admin, mem.id, self.blue.id, 185)
        self.assertEqual(pts(self.blue), (15, 185))

    def test_reserve_rule_can_be_disabled(self):
        self.event.reserve_for_slots = False
        self.event.save()
        self.assertEqual(engine.max_price(self.blue, self.event), 200)

    def test_full_team_rejected(self):
        Team.objects.filter(pk=self.blue.pk).update(capacity=1)
        engine.assign(self.event.id, self.admin, m(self.event, 1).id, self.blue.id, 3)
        with self.assertRaises(AuctionError) as cm:
            engine.assign(self.event.id, self.admin, m(self.event, 2).id, self.blue.id, 3)
        self.assertEqual(cm.exception.code, "full")

    def test_cannot_assign_twice(self):
        mem = m(self.event, 1)
        engine.assign(self.event.id, self.admin, mem.id, self.blue.id, 3)
        with self.assertRaises(AuctionError):
            engine.assign(self.event.id, self.admin, mem.id, self.red.id, 3)
        with self.assertRaises(AuctionError):
            engine.show_member(self.event.id, self.admin, member_id=mem.id)

    def test_undo_last_refunds_then_reverses_premium(self):
        engine.assign(self.event.id, self.admin, m(self.event, 1).id, None, 17)
        engine.assign(self.event.id, self.admin, m(self.event, 2).id, self.red.id, 9)
        engine.undo_last(self.event.id, self.admin)
        self.assertEqual(pts(self.red), (200, 0))
        self.assertEqual(m(self.event, 2).status, "pool")
        engine.undo_last(self.event.id, self.admin)
        self.assertEqual(m(self.event, 1).status, "pool")
        self.assertFalse(m(self.event, 1).is_premium)
        with self.assertRaises(AuctionError):
            engine.undo_last(self.event.id, self.admin)

    def test_undo_premium_round_assignment_returns_to_premium(self):
        mem = m(self.event, 1)
        engine.assign(self.event.id, self.admin, mem.id, None, 20)
        engine.assign(self.event.id, self.admin, mem.id, self.blue.id, 25)
        engine.undo_last(self.event.id, self.admin)
        mem.refresh_from_db()
        self.assertEqual((mem.status, mem.premium_price), ("premium", 20))
        self.assertEqual(pts(self.blue), (200, 0))

    def test_unassign_specific_member(self):
        engine.assign(self.event.id, self.admin, m(self.event, 1).id, self.blue.id, 4)
        engine.assign(self.event.id, self.admin, m(self.event, 2).id, self.blue.id, 6)
        engine.unassign(self.event.id, self.admin, m(self.event, 1).id)
        self.assertEqual(pts(self.blue), (194, 6))
        self.assertEqual(m(self.event, 1).status, "pool")

    def test_publish_and_stage(self):
        s = state.public_state(self.event.id)
        self.assertEqual(s["event"]["stage"], "ready")
        engine.assign(self.event.id, self.admin, m(self.event, 1).id, None, 20)
        for n in range(2, 48):
            team = max(self.teams, key=lambda t: engine.slots_left(t))
            engine.assign(self.event.id, self.admin, m(self.event, n).id, team.id, 1)
        s = state.public_state(self.event.id)
        self.assertEqual(s["event"]["stage"], "premium")
        self.assertEqual(len(s["premium"]), 1)
        engine.publish(self.event.id, self.admin)
        self.assertEqual(state.public_state(self.event.id)["event"]["stage"], "final")

    def test_full_47_member_auction_ends_17_17_16(self):
        for n in range(1, 48):
            team = max(self.teams, key=lambda t: (engine.slots_left(t), -t.id))
            engine.assign(self.event.id, self.admin, m(self.event, n).id, team.id, 2)
        sizes = [Member.objects.filter(team=t).count() + 1 for t in self.teams]
        self.assertEqual(sizes, [17, 17, 16])
        for t in Team.objects.filter(event=self.event):
            self.assertTrue(ledger.reconcile(t)[0])

    def test_reset(self):
        engine.assign(self.event.id, self.admin, m(self.event, 1).id, self.blue.id, 4)
        engine.assign(self.event.id, self.admin, m(self.event, 2).id, None, 30)
        engine.publish(self.event.id, self.admin)
        engine.reset(self.event.id, self.admin)
        self.event.refresh_from_db()
        self.assertFalse(self.event.published)
        self.assertEqual(Member.objects.exclude(status="pool").count(), 0)
        self.assertEqual(pts(self.blue), (200, 0))
        self.assertTrue(ActionLog.objects.filter(action="reset").exists())

    def test_ledger_is_immutable(self):
        engine.assign(self.event.id, self.admin, m(self.event, 1).id, self.blue.id, 4)
        tx = PointTransaction.objects.get()
        for op in (tx.save, tx.delete, lambda: PointTransaction.objects.all().delete(),
                   lambda: PointTransaction.objects.update(amount=1)):
            with self.assertRaises(ValidationError):
                op()


class ConcurrencyTests(TransactionTestCase):
    """Two admin tabs saving the same member at the same moment (real MySQL row locks)."""

    def test_same_member_assigned_once(self):
        event, admin, teams = make_auction(members=6)
        mem = m(event, 1)
        barrier, results = threading.Barrier(3), []

        def run(team):
            close_old_connections()
            try:
                barrier.wait()
                engine.assign(event.id, admin, mem.id, team.id, 5)
                results.append("ok")
            except AuctionError:
                results.append("err")
            finally:
                connection.close()

        threads = [threading.Thread(target=run, args=(t,)) for t in teams]
        [t.start() for t in threads]
        [t.join(20) for t in threads]
        self.assertEqual(results.count("ok"), 1, results)
        self.assertEqual(PointTransaction.objects.count(), 1)
        self.assertEqual(sum(Team.objects.get(pk=t.pk).spent_points for t in teams), 5)


class ShuffleTests(TestCase):
    def setUp(self):
        self.event, self.admin, self.teams = make_auction()
        self.blue, self.red, self.green = self.teams

    def sizes(self):
        return [Member.objects.filter(team=t, status="sold").count() + 1 for t in self.teams]

    def test_shuffle_everyone_gives_balanced_teams(self):
        placed, left = engine.shuffle_teams(self.event.id, self.admin, "remaining")
        self.assertEqual((placed, left), (47, 0))
        self.assertEqual(self.sizes(), [17, 17, 16])
        self.assertFalse(PointTransaction.objects.exists())  # no points involved
        self.assertTrue(all(x.shuffled and x.price == 0 for x in Member.objects.filter(event=self.event)))
        self.assertEqual(state.public_state(self.event.id)["event"]["stage"], "done")

    def test_remaining_keeps_existing_assignments(self):
        engine.assign(self.event.id, self.admin, m(self.event, 1).id, self.blue.id, 10)
        engine.shuffle_teams(self.event.id, self.admin, "remaining")
        mem = m(self.event, 1)
        self.assertEqual((mem.team_id, mem.price, mem.shuffled), (self.blue.id, 10, False))
        self.assertEqual(self.sizes(), [17, 17, 16])
        self.assertEqual(pts(self.blue), (190, 10))

    def test_all_clears_and_refunds_first(self):
        engine.assign(self.event.id, self.admin, m(self.event, 1).id, self.blue.id, 10)
        engine.shuffle_teams(self.event.id, self.admin, "all")
        self.assertEqual(pts(self.blue), (200, 0))
        self.assertTrue(m(self.event, 1).shuffled)
        self.assertEqual(self.sizes(), [17, 17, 16])
        for t in Team.objects.filter(event=self.event):
            self.assertTrue(ledger.reconcile(t)[0])

    def test_premium_members_spread_evenly(self):
        for n in range(1, 7):
            engine.assign(self.event.id, self.admin, m(self.event, n).id, None, 20)
        engine.shuffle_teams(self.event.id, self.admin, "remaining", spread_premium=True)
        per_team = [Member.objects.filter(team=t, is_premium=True).count() for t in self.teams]
        self.assertEqual(per_team, [2, 2, 2])

    def test_undo_restores_previous_state(self):
        engine.assign(self.event.id, self.admin, m(self.event, 1).id, self.blue.id, 10)
        engine.assign(self.event.id, self.admin, m(self.event, 2).id, None, 20)
        engine.shuffle_teams(self.event.id, self.admin, "all")
        engine.undo_last(self.event.id, self.admin)
        self.assertEqual((m(self.event, 1).team_id, m(self.event, 1).price), (self.blue.id, 10))
        self.assertEqual((m(self.event, 2).status, m(self.event, 2).premium_price), ("premium", 20))
        self.assertEqual(Member.objects.filter(event=self.event, status="sold").count(), 1)
        self.assertEqual(pts(self.blue), (190, 10))
        for t in Team.objects.filter(event=self.event):
            self.assertTrue(ledger.reconcile(t)[0])

    def test_leftovers_when_teams_full(self):
        Team.objects.filter(event=self.event).update(capacity=10)
        placed, left = engine.shuffle_teams(self.event.id, self.admin)
        self.assertEqual((placed, left), (30, 17))

    def test_shuffled_member_can_be_removed(self):
        engine.shuffle_teams(self.event.id, self.admin)
        engine.unassign(self.event.id, self.admin, m(self.event, 1).id)
        self.assertEqual(m(self.event, 1).status, "pool")
        with self.assertRaises(AuctionError):
            engine.shuffle_teams(self.event.id, self.admin, "bogus")

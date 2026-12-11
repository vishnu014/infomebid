"""
Concurrency tests – these use real threads and real MySQL transactions
(TransactionTestCase), so row locks and unique constraints are exercised for real.
"""
import threading

from django.db import close_old_connections, connection
from django.test import TransactionTestCase, skipUnlessDBFeature

from apps.auctions.models import AuctionBid, AuctionLot, PremiumReservation, Team, TeamMember
from apps.auctions.services import bidding, engine, ledger, premium
from apps.auctions.services.errors import AuctionError

from .helpers import make_auction, open_lot


def run_parallel(funcs):
    barrier = threading.Barrier(len(funcs))
    results = [None] * len(funcs)

    def worker(i, fn):
        close_old_connections()
        try:
            barrier.wait()
            results[i] = ("ok", fn())
        except AuctionError as exc:
            results[i] = ("err", exc.code)
        except Exception as exc:  # noqa: BLE001 – surface unexpected failures in the assertion
            results[i] = ("exc", repr(exc))
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(i, f)) for i, f in enumerate(funcs)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    return results


@skipUnlessDBFeature("has_select_for_update")
class ConcurrencyTests(TransactionTestCase):
    reset_sequences = False

    def setUp(self):
        self.event, self.admin, self.teams, self.caps = make_auction()
        self.lot = open_lot(self.event, self.admin)

    def test_simultaneous_identical_bids_only_one_wins(self):
        results = run_parallel([lambda c=c: bidding.place_bid(self.event.id, c, 5) for c in self.caps])
        oks = [r for r in results if r[0] == "ok"]
        self.assertEqual(len(oks), 1, results)
        self.assertTrue(all(r[0] in ("ok", "err") for r in results), results)
        self.assertEqual(AuctionBid.objects.filter(lot=self.lot).count(), 1)

    def test_many_concurrent_bids_keep_lot_consistent(self):
        funcs = []
        for amount in range(1, 31):
            cap = self.caps[amount % 3]
            funcs.append(lambda c=cap, a=amount: bidding.place_bid(self.event.id, c, a))
        run_parallel(funcs)
        lot = AuctionLot.objects.get(pk=self.lot.pk)
        bids = list(AuctionBid.objects.filter(lot=lot).order_by("created_at", "id"))
        self.assertEqual(lot.bid_count, len(bids))
        self.assertEqual(lot.current_bid, max(b.amount for b in bids))
        amounts = [b.amount for b in bids]
        self.assertEqual(amounts, sorted(amounts))  # strictly increasing in commit order
        for prev, nxt in zip(bids, bids[1:]):
            self.assertNotEqual(prev.team_id, nxt.team_id)  # never outbid yourself

    def test_double_confirm_sale_allocates_once(self):
        bidding.place_bid(self.event.id, self.caps[0], 10)
        engine.close_bidding(self.event.id, self.admin)
        results = run_parallel([lambda: engine.confirm_sale(self.event.id, self.admin)] * 4)
        self.assertEqual(sum(1 for r in results if r[0] == "ok"), 1, results)
        self.assertEqual(TeamMember.objects.filter(member_id=self.lot.member_id).count(), 1)
        team = Team.objects.get(pk=self.teams[0].pk)
        self.assertEqual((team.available_points, team.spent_points), (190, 10))
        self.assertTrue(ledger.reconcile(team)[0])

    def test_concurrent_premium_triggers_single_reservation(self):
        engine.close_bidding(self.event.id, self.admin)
        engine.mark_unsold(self.event.id, self.admin)
        member = self.event.members.get(member_code="M010")
        premium.nominate(self.event.id, self.caps[0], member.id)
        premium.nominate(self.event.id, self.caps[1], member.id)
        open_lot(self.event, self.admin, member)
        results = run_parallel([lambda c=c: bidding.place_bid(self.event.id, c, 15) for c in self.caps[:2]])
        self.assertEqual(sum(1 for r in results if r[0] == "ok"), 1, results)
        self.assertEqual(PremiumReservation.objects.filter(member=member).count(), 1)
        for t in Team.objects.filter(event=self.event):
            self.assertTrue(ledger.reconcile(t)[0])

"""Booked listening parties: balanced allocations, retries and withdrawal."""
import json
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from domain import archive, listeners, parties, playback, seed
from runtime.dispatch import invoke
from runtime.errors import BusinessError
from runtime.storage import connect

NOW = seed.NOW
TOUR = seed.TOUR
PARTY = seed.PARTY
ALIASES = list(seed.PARTY_ALIASES)


class PartyPlanningTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(folder) / "party.sqlite3"
        conn = connect(self.path)
        seed.seed(conn)
        seed.seed_party(conn)
        conn.commit()
        conn.close()

    def call(self, name, data, role="operator", key=None):
        return invoke(name, data, role, path=self.path, request_key=key)

    def close_conn(self):
        return connect(self.path)

    def issue_all(self, ticket=None):
        return self.call("issue-party-tickets", {
            "tour": TOUR, "aliases": ALIASES, "now": NOW, "party": PARTY,
            "ticket_prefix": PARTY,
        })

    def test_plan_isonomy_orders_and_minimums(self):
        plan = self.call("listening-party", {"tour": TOUR, "aliases": ALIASES, "now": NOW})
        counts = plan["counts"]
        boat_a, boat_b = plan["boatmen"]
        self.assertEqual(len(plan["assignments"]), 12)
        self.assertGreaterEqual(counts[boat_a], 3)
        self.assertGreaterEqual(counts[boat_b], 3)
        self.assertLessEqual(abs(counts[boat_a] - counts[boat_b]), 1)
        self.assertGreaterEqual(counts[plan["river_map"]], 4)
        self.assertEqual(max(counts.values()) - min(counts.values()), 0)

    def test_every_seat_matches_registered_conditions(self):
        plan = self.call("listening-party", {"tour": TOUR, "aliases": ALIASES, "now": NOW})
        conn = self.close_conn()
        self.addCleanup(conn.close)
        for item in plan["assignments"]:
            profile = listeners.current(conn, item["alias"], NOW)
            take = conn.execute(
                "SELECT * FROM takes WHERE recording=? AND revision=?",
                (item["recording"], item["revision"]),
            ).fetchone()
            self.assertEqual(take["language"], profile.language)
            self.assertLessEqual(take["intensity"], profile.intensity)
            self.assertLessEqual(take["seconds"], profile.budget)
            if profile.transcripts:
                self.assertIsNotNone(take["transcript"])

    def test_four_subtitle_visitors_hold_captioned_holdings(self):
        plan = self.call("listening-party", {"tour": TOUR, "aliases": ALIASES, "now": NOW})
        conn = self.close_conn()
        self.addCleanup(conn.close)
        captioned = {row["recording"] for row in conn.execute(
            "SELECT recording FROM takes WHERE transcript IS NOT NULL AND recording IN (?,?,?)",
            (*plan["boatmen"], plan["river_map"]),
        )}
        seated = {item["alias"]: item for item in plan["assignments"]}
        for alias in seed.PARTY_SUBTITLED:
            self.assertIn(seated[alias]["recording"], captioned)
        self.assertTrue(all(plan["counts"][code] >= 1 for code in captioned))

    def test_issue_creates_one_ticket_per_listener_and_retry_adds_none(self):
        first = self.issue_all()
        self.assertEqual(first["issued"], 12)
        self.assertEqual(len(first["tickets"]), 12)
        self.assertEqual(len(set(first["tickets"])), 12)
        second = self.issue_all()
        self.assertEqual(second["tickets"], first["tickets"])
        self.assertEqual(second["allocations"], first["allocations"])
        conn = self.close_conn()
        self.addCleanup(conn.close)
        self.assertEqual(conn.execute("SELECT count(*) FROM listening_queues").fetchone()[0], 12)
        self.assertEqual(
            conn.execute("SELECT count(*) FROM listening_queues WHERE ticket=?",
                         (first["tickets"][0],)).fetchone()[0], 1)

    def test_retry_returns_original_recording_after_tape_withdrawn(self):
        issued = self.issue_all()
        clip = issued["allocations"][0]
        self.call("withdraw-recording", {"recording": clip["recording"]}, "admin")
        replay = self.issue_all()
        self.assertEqual(replay["allocations"], issued["allocations"])
        history = self.call("playback-history", {"ticket": clip["ticket"]})
        self.assertEqual(history["party"]["recording"], clip["recording"])

    def test_withdrawn_ticket_cannot_be_offered_again(self):
        issued = self.issue_all()
        seat = next(item for item in issued["assignments"]
                    if item["recording"] == issued["allocations"][0]["recording"])
        self.call("withdraw-recording", {"recording": seat["recording"]}, "admin")
        with self.assertRaises(BusinessError) as denial:
            self.call("offer-segment", {"ticket": seat["ticket"], "position": 0,
                                        "device": "handset-9", "now": NOW})
        self.assertIn("retired", str(denial.exception))

    def test_first_offer_is_returned_for_repeated_device_request(self):
        issued = self.issue_all()
        clip = issued["allocations"][0]
        body = {"ticket": clip["ticket"], "position": 0, "device": "handset-3", "now": NOW}
        first = self.call("offer-segment", body)
        again = self.call("offer-segment", {**body, "now": NOW + 3})
        self.assertEqual(first, again)
        self.assertEqual(first["recording"], clip["recording"])

    def test_repeated_single_ticket_request_replays_original_result(self):
        self.call("open-listening-party", {"party": PARTY, "tour": TOUR,
                                           "aliases": ALIASES, "now": NOW})
        plan = self.call("listening-party", {"party": PARTY})
        alias = plan["assignments"][0]["alias"]
        body = {"tour": TOUR, "alias": alias, "party": PARTY, "ticket": "REPLAY-ONE", "now": NOW}
        first = self.call("issue-party-tickets", body)
        again = self.call("issue-party-tickets", {**body, "now": NOW + 5})
        self.assertEqual(first, again)
        self.assertEqual(first["recording"], plan["assignments"][0]["recording"])

    def test_issue_is_idempotent_under_same_request_key(self):
        body = {"tour": TOUR, "aliases": ALIASES, "now": NOW, "party": PARTY,
                "ticket_prefix": PARTY}
        self.call("open-listening-party", {**body, "party": PARTY})
        a = self.call("issue-party-tickets", body, key="desk-batch-1")
        b = self.call("issue-party-tickets", body, key="desk-batch-1")
        self.assertEqual(a, b)
        self.assertEqual(a["issued"], 12)

    def test_alias_outside_the_party_is_rejected_when_party_is_explicit(self):
        self.call("open-listening-party", {"party": PARTY, "tour": TOUR,
                                           "aliases": ALIASES, "now": NOW})
        body = {"tour": TOUR, "party": PARTY, "now": NOW,
                "aliases": [ALIASES[0], seed.ALIAS]}
        with self.assertRaisesRegex(BusinessError, "not seated"):
            self.call("issue-party-tickets", body)
        self.assertEqual(self.close_conn().execute(
            "SELECT count(*) FROM listening_queues").fetchone()[0], 0)

    def test_single_alias_uses_party_seat_instead_of_general_queue(self):
        self.call("open-listening-party", {"party": PARTY, "tour": TOUR,
                                           "aliases": ALIASES, "now": NOW})
        plan = self.call("listening-party", {"party": PARTY})
        seat = plan["assignments"][0]
        result = self.call("issue-listening-queue", {
            "tour": TOUR, "alias": seat["alias"], "ticket": f"{PARTY}-single", "now": NOW,
        })
        self.assertEqual(result["recording"], seat["recording"])
        self.assertEqual(len(result["timeline"]), 1)

    def test_party_too_small_is_refused(self):
        with self.assertRaisesRegex(BusinessError, "too small"):
            self.call("listening-party", {"tour": TOUR, "aliases": ALIASES[:8], "now": NOW})

    def test_reopening_with_different_listeners_conflicts(self):
        self.call("open-listening-party", {"party": PARTY, "tour": TOUR,
                                           "aliases": ALIASES, "now": NOW})
        with self.assertRaises(BusinessError):
            self.call("open-listening-party", {"party": PARTY, "tour": TOUR,
                                               "aliases": ALIASES[:11], "now": NOW})

    def test_viewers_cannot_issue_but_can_read_the_plan(self):
        with self.assertRaises(BusinessError) as denial:
            self.call("issue-party-tickets", {"tour": TOUR, "aliases": ALIASES,
                                              "party": PARTY, "now": NOW}, role="viewer")
        self.assertEqual(denial.exception.status, 403)
        self.assertIn("counts", self.call("listening-party", {"tour": TOUR,
                                                              "aliases": ALIASES, "now": NOW},
                                          role="viewer"))

    def test_infeasible_party_is_refused_without_side_effects(self):
        conn = self.close_conn()
        self.addCleanup(conn.close)
        conn.execute("UPDATE listener_profiles SET transcripts=1, intensity=0, "
                     "language='fr'")
        conn.commit()
        with self.assertRaisesRegex(BusinessError, "No balanced party plan"):
            self.call("issue-party-tickets", {"tour": TOUR, "aliases": ALIASES,
                                              "party": PARTY, "now": NOW})
        self.assertEqual(conn.execute("SELECT count(*) FROM listening_parties").fetchone()[0], 0)
        self.assertEqual(conn.execute("SELECT count(*) FROM listening_queues").fetchone()[0], 0)

    def test_two_desk_concurrent_tickets_stay_within_budget(self):
        conn = self.close_conn()
        self.addCleanup(conn.close)
        keep = []
        for index in range(20):
            key = f"BENCH-{index:02d}"
            aliases = [f"bench-{index:02d}-{who:02d}" for who in range(12)]
            keep.append((key, aliases))
            for offset, alias in enumerate(aliases):
                conn.execute(
                    "INSERT INTO listener_profiles VALUES(?,?,?,?,?,?,?,0)",
                    (alias, 1, "en", int(offset >= 8), 3, 175, NOW + 600),
                )
            parties.open_party(conn, {"party": key, "tour": TOUR, "aliases": aliases, "now": NOW})
        conn.commit()
        conn.close()

        timings = []
        lock = __import__("threading").Lock()

        def run(start):
            for index in range(start, start + 10):
                key, aliases = keep[index]
                for position, alias in enumerate(aliases):
                    begin = time.perf_counter()
                    invoke("issue-party-tickets", {
                        "tour": TOUR, "alias": alias, "party": key,
                        "ticket": f"{key}-T{position}", "now": NOW,
                    }, "operator", path=self.path)
                    with lock:
                        timings.append((time.perf_counter() - begin) * 1000)

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(run, (0, 10)))
        ordered = sorted(timings)
        self.assertEqual(len(ordered), 240)
        fast = sum(1 for value in ordered if value <= 50)
        self.assertGreaterEqual(fast, 228)
        store = connect(self.path)
        self.addCleanup(store.close)
        self.assertEqual(store.execute("SELECT count(*) FROM listening_queues").fetchone()[0], 240)


class PartyFixtureTests(unittest.TestCase):
    def test_seed_party_is_repeatable(self):
        conn = connect(":memory:")
        self.addCleanup(conn.close)
        seed.seed(conn)
        first = seed.seed_party(conn)
        self.assertEqual(seed.seed_party(conn), first)
        self.assertEqual(conn.execute(
            "SELECT count(*) FROM listener_profiles WHERE alias LIKE 'ferry-visitor-%'").fetchone()[0], 12)


class SubtitleCapacityTests(unittest.TestCase):
    """With only one captioned boatman the four subtitle visitors still get seats."""

    def setUp(self):
        self.conn = connect(":memory:")
        self.addCleanup(self.conn.close)
        now = seed.NOW
        for key, gallery, subject, caption, seconds, language, transcript, intensity, window in seed.PARTY_TAPES:
            archive.register(self.conn, {"recording": key, "gallery": gallery, "subject": subject})
            take = archive.add_take(self.conn, {
                "recording": key, "caption": caption, "seconds": seconds, "language": language,
                "transcript": transcript, "intensity": intensity,
                "observed": now - 60, "expires": now + window,
            })
            archive.approve(self.conn, {**take, "now": now - 20, "expected": 0})
        from domain import exhibition
        exhibition.schedule(self.conn, {"tour": "TINY", "title": "Tiny", "opens": now - 600,
                                        "closes": now + 900})
        for index, gallery in enumerate(("map", "ledger")):
            exhibition.assign_gallery(self.conn, {
                "tour": "TINY", "expected": index, "gallery": gallery, "starts": now - 300,
                "stops": now + 700, "required": True, "emphasis": 3,
            })
        exhibition.publish(self.conn, {"tour": "TINY", "expected": 2})
        for index, alias in enumerate(seed.PARTY_ALIASES):
            listeners.set_profile(self.conn, {
                "alias": alias, "expected": 0, "now": now - 40, "consent_until": now + 600,
                "language": "en", "transcripts": index >= 8, "intensity": 3, "budget": 175,
            })
        # Only the first boatman keeps captions; the map is uncaptioned.
        self.conn.execute("UPDATE takes SET transcript=NULL WHERE recording=?", ("REC-RIVER-MAP",))
        self.conn.commit()

    def test_subtitle_visitors_all_receive_the_captioned_boatman(self):
        plan = parties.preview(self.conn, {"tour": "TINY", "aliases": list(seed.PARTY_ALIASES),
                                           "now": seed.NOW})
        seated = {item["alias"]: item for item in plan["assignments"]}
        captioned = "REC-BOATMAN-ONE"
        for alias in seed.PARTY_SUBTITLED:
            self.assertEqual(seated[alias]["recording"], captioned)
        self.assertGreaterEqual(plan["counts"][captioned], len(seed.PARTY_SUBTITLED))
        self.assertEqual(plan["counts"], {captioned: 4, "REC-BOATMAN-TWO": 4, "REC-RIVER-MAP": 4})

"""Install a complete, reproducible travelling archive programme."""
from domain import archive, exhibition, listeners, parties, playback, programme

NOW = 2_000_000_000
TOUR = "RIVER-ARCHIVE"
ALIAS = "listening-desk"
PARTY = "FERRY-BOOKING-A"
PARTY_ALIASES = tuple(f"ferry-visitor-{index:02d}" for index in range(1, 13))
PARTY_SUBTITLED = PARTY_ALIASES[-4:]
PARTY_TAPES = (
    ("REC-BOATMAN-ONE", "ledger", "oral histories", "Boatman's first account",
     80, "en", "The first boatman recalls the winter crossing.", 3, 600),
    ("REC-BOATMAN-TWO", "ledger", "oral histories", "Boatman's second account",
     90, "en", None, 3, 600),
    ("REC-RIVER-MAP", "map", "surveys", "Reading the river map",
     75, "en", "The chart marks two seasonal crossings.", 2, 600),
)
RECORDINGS = (
    ("REC-MAP", "map", "surveys", "River crossing survey", 70, "en", "Drawings trace a seasonal ferry crossing.", 2, 420),
    ("REC-MAP-LONG", "map", "surveys", "Full chart commentary", 165, "en", "The flood line was moved twice.", 2, 600),
    ("REC-DESK", "ledger", "oral histories", "A ledger keeper speaks", 85, "en", "The keeper explains the toll ledger.", 3, 220),
    ("REC-FR", "ledger", "oral histories", "Écouter le registre", 40, "fr", "Le registre décrit le départ.", 2, 400),
    ("REC-DIRTY", "ledger", "surveys", "Uncaptioned recording", 60, "en", None, 0, 400),
    ("REC-TOOLS", "instruments", "objects", "The river gauge", 100, "en", "A marked instrument measured river depth.", 1, 250),
)


def seed(conn):
    if conn.execute("SELECT 1 FROM tours WHERE code=?", (TOUR,)).fetchone():
        return {"tour": TOUR, "listener": ALIAS, "demo_time": NOW}
    for key, gallery, subject, caption, seconds, language, transcript, intensity, window in RECORDINGS:
        archive.register(conn, {"recording": key, "gallery": gallery, "subject": subject})
        take = archive.add_take(conn, {
            "recording": key, "caption": caption, "seconds": seconds, "language": language,
            "transcript": transcript, "intensity": intensity, "observed": NOW-60, "expires": NOW+window,
        })
        archive.approve(conn, {**take, "now": NOW-20, "expected": 0})
    exhibition.schedule(conn, {"tour": TOUR, "title": "Mapping Ferry Town", "opens": NOW-600, "closes": NOW+900})
    for index, gallery in enumerate(("map", "ledger", "instruments")):
        exhibition.assign_gallery(conn, {
            "tour": TOUR, "expected": index, "gallery": gallery, "starts": NOW-300, "stops": NOW+700,
            "required": index < 2, "emphasis": 4-index,
        })
    exhibition.publish(conn, {"tour": TOUR, "expected": 3})
    listeners.set_profile(conn, {
        "alias": ALIAS, "expected": 0, "now": NOW-40, "consent_until": NOW+600,
        "language": "en", "transcripts": True, "intensity": 3, "budget": 175,
        "interests": [{"subject": "oral histories", "weight": 5}],
    })
    return {"tour": TOUR, "listener": ALIAS, "demo_time": NOW}


def seed_party(conn):
    """Install the three freshly approved tapes and the twelve booked listeners."""
    if conn.execute("SELECT 1 FROM recordings WHERE code=?", (PARTY_TAPES[0][0],)).fetchone():
        return {"party": PARTY, "party_aliases": list(PARTY_ALIASES), "demo_time": NOW}
    for key, gallery, subject, caption, seconds, language, transcript, intensity, window in PARTY_TAPES:
        archive.register(conn, {"recording": key, "gallery": gallery, "subject": subject})
        take = archive.add_take(conn, {
            "recording": key, "caption": caption, "seconds": seconds, "language": language,
            "transcript": transcript, "intensity": intensity, "observed": NOW-60, "expires": NOW+window,
        })
        archive.approve(conn, {**take, "now": NOW-20, "expected": 0})
    for alias in PARTY_ALIASES:
        listeners.set_profile(conn, {
            "alias": alias, "expected": 0, "now": NOW-40, "consent_until": NOW+600,
            "language": "en", "transcripts": alias in PARTY_SUBTITLED, "intensity": 3,
            "budget": 175, "interests": [{"subject": "oral histories", "weight": 4}],
        })
    return {"party": PARTY, "party_aliases": list(PARTY_ALIASES), "demo_time": NOW}


def demo(conn):
    payload = {"tour": TOUR, "alias": ALIAS, "now": NOW}
    clean = programme.build(conn, {**payload, "ticket": "DESK-SATURDAY"})
    first = playback.offer(conn, {"ticket": "DESK-SATURDAY", "position": 0, "device": "handset-2", "now": NOW})
    playback.acknowledge(conn, {"ticket": "DESK-SATURDAY", "position": 0,
                                "device": "handset-2", "now": NOW+first["seconds"]})
    archive.retire(conn, {"recording": "REC-MAP"})
    altered = programme.preview(conn, payload)
    return {"normal": clean, "played": first, "after_tape_withdrawal": altered,
            "receipts": playback.history(conn, {"ticket": "DESK-SATURDAY"})}


def demo_party(conn):
    """Open the twelve-person booking, hand out every ticket, show one replay."""
    seed_party(conn)
    plan = parties.preview(conn, {"tour": TOUR, "aliases": list(PARTY_ALIASES), "now": NOW})
    opened = parties.open_party(conn, {"party": PARTY, "tour": TOUR,
                                       "aliases": list(PARTY_ALIASES), "now": NOW})
    issued = parties.issue(conn, {"party": PARTY, "tour": TOUR,
                                  "aliases": list(PARTY_ALIASES), "ticket_prefix": PARTY,
                                  "now": NOW})
    replay = parties.issue(conn, {"party": PARTY, "tour": TOUR,
                                  "aliases": list(PARTY_ALIASES), "ticket_prefix": PARTY,
                                  "now": NOW + 3})
    return {"plan": plan, "opened": opened, "issued": issued, "replay_tickets": replay["allocations"]}

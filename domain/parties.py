"""Balanced one-segment listening assignments for booked exhibition parties.

A party is opened with the complete list of listener aliases before the visitors
reach the desk.  The plan reserves each visitor one seat on one of three
holdings: two boatmen's oral accounts and the river-map commentary.  Seat counts
stay as close as the visitors' registered conditions allow while honouring the
hard minimums -- each boatman at least three seats, the two boatmen differing by
at most one, the river map at least four -- and every visitor's language,
caption, intensity, duration and gallery-window requirements.

Tickets continue to be issued through the ordinary listening-queue interface.
When an alias belongs to an open party the issued queue holds exactly the
reserved single segment; repeating the same request returns that same segment
without adding another ticket or playback receipt.
"""
from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations
import json

from domain import archive, exhibition, listeners
from runtime.errors import BusinessError

ROLE_ORDER = ("boatman_a", "boatman_b", "river_map")
ROLE_LABEL = {"boatman_a": "boatman", "boatman_b": "boatman", "river_map": "map"}
MIN_BOATMAN = 3
MIN_MAP = 4
MAX_ALIASES = 64

MAP_SUBJECT = ("map", "survey", "chart", "cartograph", "河图", "地图", "测绘", "舆图")
BOAT_SUBJECT = ("oral", "interview", "boatman", "boatwomen", "boatmen", "ferryman",
                "ferrymen", "ferrywoman", "history", "histories", "口述", "船工",
                "访谈", "叙述", "摆渡")
MAP_GALLERY = ("map", "maps", "chart", "survey", "河图", "地图", "测绘")
BOAT_GALLERY = ("oral", "ledger", "desk", "boat", "ferry", "hearing", "口述", "船工")
MAP_CODE = ("map", "chart", "河图", "地图", "舆图")
BOAT_CODE = ("boat", "ferry", "oral", "口述", "船工")


def label(value, field):
    if not isinstance(value, str):
        raise BusinessError(f"{field} must be text", 400)
    value = archive.normalize("NFKC", value).strip()
    if not value or len(value) > 80 or any(ord(character) < 32 for character in value):
        raise BusinessError(f"{field} must contain 1 through 80 printable characters", 400)
    return value


def party_aliases(data):
    raw = data.get("aliases")
    if not isinstance(raw, list) or not raw or len(raw) > MAX_ALIASES:
        raise BusinessError(f"Party aliases must list between 1 and {MAX_ALIASES} listeners", 400)
    aliases = [label(item, "alias") for item in raw]
    if len(set(aliases)) != len(aliases):
        raise BusinessError("Party aliases must be unique after normalization", 400)
    return aliases


@dataclass(frozen=True)
class Member:
    alias: str
    profile: object


def profile_map(conn, aliases, now):
    """Load every listener profile and its interests in two queries."""
    if not aliases:
        return {}
    marks = ",".join("?" for _ in aliases)
    rows = conn.execute(
        f"SELECT * FROM listener_profiles WHERE alias IN ({marks})", tuple(aliases)
    ).fetchall()
    found = {row["alias"]: row for row in rows}
    missing = [alias for alias in aliases if alias not in found]
    if missing:
        raise BusinessError(f"Party listener {missing[0]} has no registered listening profile", 404)
    interests = {}
    for row in conn.execute(
        f"SELECT alias,subject,weight FROM listener_interests WHERE alias IN ({marks})", tuple(aliases)
    ):
        interests.setdefault(row["alias"], {})[row["subject"]] = row["weight"]
    result = {}
    for alias, row in found.items():
        personalize = not row["revoked"] and now < row["consent_until"]
        result[alias] = listeners.Preferences(
            revision=row["revision"], language=row["language"],
            transcripts=bool(row["transcripts"]), intensity=row["intensity"],
            budget=row["budget"] if personalize else min(listeners.DEFAULT_BUDGET, row["budget"]),
            interests=interests.get(alias, {}) if personalize else {},
            personalized=personalize,
        )
    return result


def classify(row):
    subject = row["subject"].casefold()
    gallery = row["gallery"].casefold()
    code = row["recording"].casefold()
    on_map = any(term in subject for term in MAP_SUBJECT) \
        or any(term in gallery for term in MAP_GALLERY) or any(term in code for term in MAP_CODE)
    oral = any(term in subject for term in BOAT_SUBJECT) \
        or any(term in gallery for term in BOAT_GALLERY) or any(term in code for term in BOAT_CODE)
    return on_map, oral


def _map_of(triple):
    pure = [row for row in triple if classify(row)[0] and not classify(row)[1]]
    if len(pure) == 1:
        return pure[0]
    for field in ("gallery", "subject"):
        counts = {}
        for row in triple:
            counts[row[field]] = counts.get(row[field], 0) + 1
        unique = [row for row in triple if counts[row[field]] == 1]
        if len(unique) == 1:
            return unique[0]
    return sorted(triple, key=lambda row: row["recording"])[-1]


def _open_rows(conn, now, galleries):
    return [dict(row) for row in archive.available(conn, now) if row["gallery"] in galleries]


def _explicit_codes(data):
    boatmen = data.get("boatmen")
    map_code = data.get("river_map", data.get("map"))
    source = data.get("recordings")
    if isinstance(source, dict):
        if boatmen is not None:
            raise BusinessError("Boatman selection is ambiguous", 400)
        boatmen = source.get("boatmen")
        map_code = source.get("river_map", source.get("map", map_code))
    elif isinstance(source, list):
        if boatmen is not None or map_code is not None:
            raise BusinessError("Recording selection is ambiguous", 400)
        if len(source) != 3:
            raise BusinessError("A recording selection must name exactly three recordings", 400)
        return "list", [label(item, "recording") for item in source]
    elif source is not None:
        raise BusinessError("Recordings selection must be a list or an object", 400)
    if boatmen is None and map_code is None:
        return None
    if not isinstance(boatmen, list) or len(boatmen) != 2 or map_code is None:
        raise BusinessError("An explicit selection needs two boatmen and one river map", 400)
    return "roles", [label(boatmen[0], "recording"), label(boatmen[1], "recording"),
                     label(map_code, "recording")]


def _holdings(conn, data, now, galleries):
    """Return candidate holdings, best (and explicit) selections first."""
    rows = sorted(_open_rows(conn, now, galleries), key=lambda row: row["recording"])
    specification = _explicit_codes(data)
    if specification is not None:
        kind, codes = specification
        if len(set(codes)) != 3:
            raise BusinessError("Party holdings must be three distinct recordings", 400)
        by_code = {row["recording"]: row for row in rows}
        selected = []
        for code in codes:
            if code not in by_code:
                raise BusinessError(f"Recording {code} is not approved and inside an open gallery", 404)
            selected.append(by_code[code])
        if kind == "list":
            map_row = _map_of(selected)
            boatmen = [row for row in selected if row is not map_row]
            holdings = {"boatman_a": boatmen[0], "boatman_b": boatmen[1], "river_map": map_row}
        else:
            holdings = {"boatman_a": selected[0], "boatman_b": selected[1], "river_map": selected[2]}
        return [(0, holdings)]

    map_rows = [row for row in rows if classify(row)[0]]
    boat_rows = [row for row in rows if classify(row)[1]]
    candidates = []
    for first, second in combinations(boat_rows, 2):
        for map_row in map_rows:
            if len({first["recording"], second["recording"], map_row["recording"]}) != 3:
                continue
            penalty = sum(1 for row in (first, second, map_row) if all(classify(row)))
            key = (penalty, first["recording"], second["recording"], map_row["recording"])
            candidates.append((key, {"boatman_a": first, "boatman_b": second, "river_map": map_row}))
    if not candidates and len(rows) == 3:
        map_row = _map_of(rows)
        boatmen = [row for row in rows if row is not map_row]
        candidates.append(((1, 0, ""), {"boatman_a": boatmen[0], "boatman_b": boatmen[1],
                                        "river_map": map_row}))
    candidates.sort(key=lambda item: item[0])
    return [(key[0], holdings) for key, holdings in candidates[:200]]


def _distributions(size):
    for first in range(MIN_BOATMAN, size + 1):
        for second in range(MIN_BOATMAN, size - first + 1):
            seats = size - first - second
            if seats < MIN_MAP or abs(first - second) > 1:
                continue
            yield {"boatman_a": first, "boatman_b": second, "river_map": seats}


def _seat_map(eligible, counts):
    slots = [role for role in ROLE_ORDER for _ in range(counts[role])]
    reach = [[slot for slot, role in enumerate(slots) if role in roles] for roles in eligible]
    matched = [-1] * len(slots)

    def augment(index, seen):
        for slot in reach[index]:
            if slot in seen:
                continue
            seen.add(slot)
            if matched[slot] < 0 or augment(matched[slot], seen):
                matched[slot] = index
                return True
        return False

    for index in sorted(range(len(eligible)), key=lambda item: (len(reach[item]), item)):
        if not augment(index, set()):
            return None
    return {index: slots[slot] for slot, index in enumerate(matched) if index >= 0}


def _fit(eligible, size):
    best = None
    for counts in _distributions(size):
        seats = _seat_map(eligible, counts)
        if seats is None:
            continue
        values = list(counts.values())
        key = (max(values) - min(values),
               abs(counts["boatman_a"] + counts["boatman_b"] - counts["river_map"]),
               -min(values), counts["boatman_a"], counts["boatman_b"], counts["river_map"])
        if best is None or key < best[0]:
            best = (key, counts, seats)
    return best


def eligible(row, gallery, profile, now):
    if row["language"] != profile.language:
        return False
    if profile.transcripts and not row["transcript"]:
        return False
    if row["intensity"] > profile.intensity:
        return False
    if row["seconds"] > profile.budget:
        return False
    return now + row["seconds"] <= min(row["expires"], gallery["stops"])


def _plan(conn, data, now):
    aliases = party_aliases(data)
    if len(aliases) < MIN_BOATMAN * 2 + MIN_MAP:
        raise BusinessError("Party is too small to seat two boatmen and the river map",
                            code="party_unavailable")
    tour_key = archive.text(data, "tour")
    tour, _, galleries = exhibition.active(conn, tour_key, now)
    profiles = profile_map(conn, aliases, now)
    members = [Member(alias, profiles[alias]) for alias in aliases]
    size = len(aliases)

    best = None
    for candidate_key, holdings in _holdings(conn, data, now, galleries):
        eligible_roles = [
            frozenset(role for role, row in holdings.items()
                      if eligible(row, galleries[row["gallery"]], member.profile, now))
            for member in members
        ]
        fit = _fit(eligible_roles, size)
        if fit is None:
            continue
        fit_key, counts, seats = fit
        key = (fit_key, candidate_key)
        if best is None or key < best[0]:
            best = (key, holdings, counts, seats)
    if best is None:
        raise BusinessError("No balanced party plan fits every visitor's listening conditions",
                            code="party_unavailable")

    _, holdings, counts, seats = best
    assignments = []
    for index, member in enumerate(members):
        row = holdings[seats[index]]
        assignments.append({
            "alias": member.alias, "position": index, "role": ROLE_LABEL[seats[index]],
            "recording": row["recording"], "revision": row["revision"],
            "gallery": row["gallery"], "subject": row["subject"], "seconds": row["seconds"],
            "expires": min(row["expires"], galleries[row["gallery"]]["stops"]),
            "ticket": None, "issued_at": None,
        })
    boatmen = [holdings["boatman_a"]["recording"], holdings["boatman_b"]["recording"]]
    river_map = holdings["river_map"]["recording"]
    digest = sha256(json.dumps([aliases, boatmen, river_map, counts, tour["epoch"]],
                               sort_keys=True).encode()).hexdigest()
    return {
        "party": label(data.get("party", "party-" + digest[:16]), "party"),
        "tour": tour_key, "as_of": now, "epoch": tour["epoch"], "size": size,
        "boatmen": boatmen, "river_map": river_map,
        "counts": {boatmen[0]: counts["boatman_a"], boatmen[1]: counts["boatman_b"],
                   river_map: counts["river_map"]},
        "assignments": assignments, "tickets": [], "issued": 0,
        "expires": tour["closes"], "digest": digest,
    }


def _public(plan):
    return {key: value for key, value in plan.items() if key != "digest"}


def _store(conn, plan):
    aliases = [item["alias"] for item in plan["assignments"]]
    conn.execute(
        "INSERT INTO listening_parties VALUES(?,?,?,?,?,?,?,?,?,?)",
        (plan["party"], plan["tour"], plan["as_of"], plan["epoch"], plan["size"],
         json.dumps(aliases), json.dumps(plan["boatmen"]), plan["river_map"],
         plan["digest"], plan["expires"]),
    )
    conn.executemany(
        "INSERT INTO party_assignments(party,position,alias,role,recording,revision,gallery,"
        "subject,seconds,expires,ticket,issued_at) VALUES(?,?,?,?,?,?,?,?,?,?,NULL,NULL)",
        [(plan["party"], item["position"], item["alias"], item["role"], item["recording"],
          item["revision"], item["gallery"], item["subject"], item["seconds"], item["expires"])
         for item in plan["assignments"]],
    )


def read_party(conn, key):
    row = conn.execute("SELECT * FROM listening_parties WHERE party=?", (key,)).fetchone()
    if row is None:
        raise BusinessError("Unknown listening party", 404)
    return row


def _seats(conn, key):
    return [dict(row) for row in conn.execute(
        "SELECT * FROM party_assignments WHERE party=? ORDER BY position", (key,)
    )]


def _status(conn, key, assignments=None):
    party = read_party(conn, key)
    rows = assignments if assignments is not None else _seats(conn, key)
    recordings = json.loads(party["boatmen"]) + [party["river_map"]]
    return {
        "party": key, "tour": party["tour"], "as_of": party["as_of"], "epoch": party["epoch"],
        "size": party["size"], "boatmen": json.loads(party["boatmen"]),
        "river_map": party["river_map"],
        "counts": {code: sum(row["recording"] == code for row in rows) for code in recordings},
        "assignments": rows, "tickets": [row["ticket"] for row in rows if row["ticket"]],
        "issued": sum(1 for row in rows if row["ticket"]), "expires": party["expires"],
    }


def preview(conn, data, role=None):
    if "aliases" in data:
        return _public(_plan(conn, data, archive.timepoint(data, "now")))
    return _status(conn, archive.text(data, "party"))


def seated(conn, data):
    """True when this alias already holds a seat in an open party of this tour."""
    if "alias" not in data or "tour" not in data:
        return False
    now = archive.timepoint(data, "now")
    return _locate(conn, data, now) is not None


def preview_alias(conn, data, now):
    """Show the reserved segment for one visitor already seated in a party."""
    seat = _locate(conn, data, now)
    if seat is None:
        return None
    profile = listeners.current(conn, seat["alias"], now)
    digest = sha256(json.dumps([seat["recording"], seat["revision"], seat["seconds"],
                                profile.revision, profile.budget],
                               sort_keys=True).encode()).hexdigest()
    return {
        "ticket": seat["ticket"], "party": seat["party"], "tour": seat["tour"],
        "as_of": seat["as_of"], "epoch": seat["epoch"], "alias": seat["alias"],
        "profile_revision": profile.revision, "personalized": profile.personalized,
        "duration": seat["seconds"], "budget": profile.budget, "gaps": {}, "filtered": {},
        "eligibility": digest, "timeline": [{
            "recording": seat["recording"], "revision": seat["revision"],
            "gallery": seat["gallery"], "subject": seat["subject"],
            "seconds": seat["seconds"], "expires": seat["expires"], "score": 0,
        }],
    }


def open_party(conn, data, role=None):
    now = archive.timepoint(data, "now")
    planned = _plan(conn, data, now)
    key = planned["party"]
    previous = conn.execute("SELECT * FROM listening_parties WHERE party=?", (key,)).fetchone()
    aliases = [item["alias"] for item in planned["assignments"]]
    if previous:
        if previous["tour"] != planned["tour"] or json.loads(previous["aliases"]) != aliases:
            raise BusinessError("Listening party is already open with different listeners", code="party_exists")
        return _status(conn, key)
    _store(conn, planned)
    return _status(conn, key)


def close_party(conn, data, role=None):
    key = archive.text(data, "party")
    read_party(conn, key)
    conn.execute("DELETE FROM party_assignments WHERE party=?", (key,))
    conn.execute("DELETE FROM listening_parties WHERE party=?", (key,))
    return {"party": key, "closed": True}


def _locate(conn, data, now, ticket=None):
    """Find a party seat for the dotted alias, honouring an explicit party or ticket."""
    alias = archive.text(data, "alias")
    tour = archive.text(data, "tour")
    key = archive.text(data, "party") if "party" in data else None
    query = ("SELECT pa.*, p.tour, p.as_of, p.epoch, p.expires AS party_expires "
             "FROM party_assignments pa JOIN listening_parties p ON p.party=pa.party "
             "WHERE pa.alias=? AND p.tour=? AND p.expires>?")
    values = [alias, tour, now]
    if key is not None:
        rows = conn.execute(query + " AND pa.party=?", (*values, key)).fetchall()
        if not rows:
            raise BusinessError(f"Listener {alias} is not seated in party {key}", 404)
    else:
        rows = conn.execute(query, tuple(values)).fetchall()
        if not rows:
            return None
        if ticket is not None and len(rows) > 1:
            rows = [row for row in rows if row["ticket"] == ticket] or rows
        if len(rows) > 1:
            raise BusinessError("Listener belongs to several open parties; name the party",
                                code="party_ambiguous")
    seat = dict(rows[0])
    seat["party_expires"] = seat.pop("party_expires")
    return seat


def _ticket_names(data, party, seats):
    supplied = data.get("tickets")
    prefix = data.get("ticket_prefix")
    if supplied is None:
        if prefix is None and "ticket" in data:
            prefix = archive.text(data, "ticket")
        if prefix is None:
            return {seat["alias"]: f"{party}-{seat['position']}" for seat in seats}
        return {seat["alias"]: f"{prefix}-{seat['position']}" for seat in seats}
    names = {}
    if isinstance(supplied, list) and all(isinstance(item, str) for item in supplied):
        if len(supplied) != len(seats):
            raise BusinessError("Party ticket list does not match the selected listeners", 400)
        names = {seat["alias"]: label(supplied[index], "ticket") for index, seat in enumerate(seats)}
    elif isinstance(supplied, list) and all(isinstance(item, dict) for item in supplied):
        for item in supplied:
            names[label(item.get("alias"), "alias")] = label(item.get("ticket"), "ticket")
    elif isinstance(supplied, dict):
        names = {label(alias, "alias"): label(ticket, "ticket") for alias, ticket in supplied.items()}
    else:
        raise BusinessError("Party tickets must be names or alias/ticket objects", 400)
    for seat in seats:
        if seat["alias"] not in names:
            raise BusinessError(f"Party ticket missing for {seat['alias']}", 400)
    if len({value for value in names.values()}) != len(names):
        raise BusinessError("Party ticket names must be unique", 400)
    return names


def _tour_context(conn, tour_key, now):
    tour, _, galleries = exhibition.active(conn, tour_key, now)
    return tour, galleries


def _issue(conn, seats, tickets, party, data, now):
    tour, galleries = _tour_context(conn, seats[0]["tour"], now)
    if tour["epoch"] != seats[0]["epoch"]:
        raise BusinessError("Exhibit plan changed since the party was planned", code="exhibit_changed")
    current = {row["recording"]: row for row in archive.available(conn, now)}
    profiles = profile_map(conn, [seat["alias"] for seat in seats], now)
    pending = []
    booked = []
    results = []
    for seat in seats:
        ticket = tickets[seat["alias"]]
        if seat["ticket"]:
            if seat["ticket"] != ticket:
                raise BusinessError("This listener already has a different party ticket",
                                    code="party_ticket_conflict")
            queue = conn.execute("SELECT * FROM listening_queues WHERE ticket=?",
                                 (ticket,)).fetchone()
            if queue is None:
                raise BusinessError("Party ticket receipt is missing", code="party_ticket_conflict")
            results.append(_queue_result(conn, queue, party, seat["role"]))
            continue
        if seat["party_expires"] <= now:
            raise BusinessError("Listening party has expired", code="party_expired")
        if conn.execute("SELECT 1 FROM listening_queues WHERE ticket=?", (ticket,)).fetchone():
            raise BusinessError("Queue ticket is already issued")
        take = current.get(seat["recording"])
        if take is None or take["revision"] != seat["revision"]:
            raise BusinessError("Take was replaced, retired or expired", code="take_changed")
        gallery = galleries.get(take["gallery"])
        if gallery is None:
            raise BusinessError("Gallery closed before this party seat could play", code="gallery_closed")
        profile = profiles[seat["alias"]]
        if not eligible(take, gallery, profile, now):
            raise BusinessError("Reserved segment no longer fits this visitor's listening conditions",
                                code="party_seat_unavailable")
        item = {"recording": take["recording"], "revision": take["revision"],
                "gallery": take["gallery"], "subject": take["subject"],
                "seconds": take["seconds"], "expires": min(take["expires"], gallery["stops"]),
                "score": 0}
        digest = sha256(json.dumps([item, profile.revision, profile.budget],
                                   sort_keys=True).encode()).hexdigest()
        pending.append((ticket, seat["tour"], seat["alias"], seat["as_of"], tour["epoch"],
                        profile.revision, item["seconds"], json.dumps([item]), "{}", digest))
        booked.append((ticket, now, party, seat["alias"]))
        results.append(_queue_live(ticket, seat, item, profile, digest))
    if pending:
        conn.executemany("INSERT INTO listening_queues VALUES(?,?,?,?,?,?,?,?,?,?)", pending)
        conn.executemany(
            "UPDATE party_assignments SET ticket=?,issued_at=? WHERE party=? AND alias=?", booked
        )
    return results


def _queue_live(ticket, seat, item, profile, digest):
    return {
        "ticket": ticket, "tour": seat["tour"], "as_of": seat["as_of"], "epoch": seat["epoch"],
        "alias": seat["alias"], "profile_revision": profile.revision,
        "personalized": profile.personalized, "duration": item["seconds"], "budget": profile.budget,
        "gaps": {}, "eligibility": digest, "timeline": [item], "filtered": {},
        "party": seat["party"], "role": seat["role"],
        "recording": item["recording"], "revision": item["revision"],
    }


def _queue_live(ticket, seat, item, profile, digest):
    return {
        "ticket": ticket, "tour": seat["tour"], "as_of": seat["as_of"], "epoch": seat["epoch"],
        "alias": seat["alias"], "profile_revision": profile.revision,
        "personalized": profile.personalized, "duration": item["seconds"], "budget": profile.budget,
        "gaps": {}, "eligibility": digest, "timeline": [item], "filtered": {},
        "party": seat["party"], "role": seat["role"],
        "recording": item["recording"], "revision": item["revision"],
    }


def _queue_result(conn, queue, party, role):
    timeline = json.loads(queue["timeline"])
    profile = listeners.current(conn, queue["alias"], queue["as_of"])
    return {
        "ticket": queue["ticket"], "tour": queue["tour"], "as_of": queue["as_of"],
        "epoch": queue["epoch"], "alias": queue["alias"],
        "profile_revision": queue["profile_revision"], "personalized": profile.personalized,
        "duration": queue["duration"], "budget": profile.budget, "gaps": json.loads(queue["missing"]),
        "eligibility": queue["eligible_digest"], "timeline": timeline, "filtered": {},
        "party": party, "role": role,
        "recording": timeline[0]["recording"], "revision": timeline[0]["revision"],
    }


def _issue_single(conn, data, now):
    seat = _locate(conn, data, now, data.get("ticket"))
    if seat is None:
        return None
    party = seat["party"]
    ticket = archive.text(data, "ticket") if "ticket" in data else f"{party}-{seat['position']}"
    return _issue(conn, [seat], {seat["alias"]: ticket}, party, data, now)[0]


def _rows_to_seats(conn, party, aliases):
    rows = _seats(conn, party["party"])
    by_alias = {row["alias"]: row for row in rows}
    seats = []
    for alias in aliases:
        seat = by_alias.get(alias)
        if seat is None:
            raise BusinessError(f"Listener {alias} is not seated in party {party['party']}", 404)
        seats.append(dict(seat, party=party["party"], tour=party["tour"], epoch=party["epoch"],
                          as_of=party["as_of"], party_expires=party["expires"]))
    return seats


def _batch(conn, data, now):
    aliases = party_aliases(data)
    key = archive.text(data, "party") if "party" in data else None
    tour_key = archive.text(data, "tour")
    existing = key is not None and conn.execute(
        "SELECT 1 FROM listening_parties WHERE party=?", (key,)
    ).fetchone()
    if key is not None and existing:
        party = read_party(conn, key)
        if party["tour"] != tour_key:
            raise BusinessError("Listening party belongs to another exhibition", 409)
        seats = _rows_to_seats(conn, party, aliases)
    else:
        located = [_locate(conn, {"alias": alias, "tour": tour_key}, now) for alias in aliases]
        found = [seat["party"] for seat in located if seat is not None]
        if found and (len(set(found)) > 1 or len(found) != len(located)):
            raise BusinessError("Party tickets cannot mix listeners from different parties",
                                code="party_ambiguous")
        if found and key is not None and found[0] != key:
            raise BusinessError(f"These listeners are already seated in party {found[0]}",
                                code="party_exists")
        if found:
            party = read_party(conn, found[0])
            if party["tour"] != tour_key:
                raise BusinessError("Listening party belongs to another exhibition", 409)
            seats = _rows_to_seats(conn, party, aliases)
        else:
            planned = _plan(conn, data, now)
            key = planned["party"]
            _store(conn, planned)
            seats = [dict(item, party=key, tour=planned["tour"], epoch=planned["epoch"],
                          as_of=now, party_expires=planned["expires"])
                     for item in planned["assignments"]]
    key = seats[0]["party"]
    tickets = _ticket_names(data, key, seats)
    results = _issue(conn, seats, tickets, key, data, now)
    return {
        "party": key, "tour": seats[0]["tour"], "as_of": now,
        "assignments": results, "tickets": [item["ticket"] for item in results],
        "issued": len(results),
        "allocations": [{"alias": item["alias"], "ticket": item["ticket"],
                         "recording": item["recording"], "revision": item["revision"],
                         "role": item["role"]} for item in results],
    }


def issue(conn, data, role=None):
    now = archive.timepoint(data, "now")
    if "aliases" in data:
        return _batch(conn, data, now)
    result = _issue_single(conn, data, now)
    if result is None:
        raise BusinessError("No listening party is open for this visitor", 404)
    return result

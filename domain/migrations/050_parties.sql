CREATE TABLE IF NOT EXISTS listening_parties (
  party TEXT PRIMARY KEY,
  tour TEXT NOT NULL REFERENCES tours(code),
  as_of INTEGER NOT NULL,
  epoch INTEGER NOT NULL,
  size INTEGER NOT NULL CHECK(size > 0),
  aliases TEXT NOT NULL,
  boatmen TEXT NOT NULL,
  river_map TEXT NOT NULL,
  plan_digest TEXT NOT NULL,
  expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS party_assignments (
  party TEXT NOT NULL REFERENCES listening_parties(party) ON DELETE CASCADE,
  position INTEGER NOT NULL CHECK(position >= 0),
  alias TEXT NOT NULL REFERENCES listener_profiles(alias),
  role TEXT NOT NULL CHECK(role IN ('boatman','map')),
  recording TEXT NOT NULL,
  revision INTEGER NOT NULL,
  gallery TEXT NOT NULL,
  subject TEXT NOT NULL,
  seconds INTEGER NOT NULL CHECK(seconds > 0),
  expires INTEGER NOT NULL,
  ticket TEXT,
  issued_at INTEGER,
  PRIMARY KEY(party, alias),
  UNIQUE(party, position),
  FOREIGN KEY(recording, revision) REFERENCES takes(recording, revision)
);
CREATE INDEX IF NOT EXISTS party_assignment_alias ON party_assignments(alias, ticket);

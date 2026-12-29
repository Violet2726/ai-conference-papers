BEGIN;

CREATE TABLE IF NOT EXISTS accounts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  subject text NOT NULL UNIQUE,
  email text NOT NULL,
  name text NOT NULL DEFAULT '',
  revision bigint NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now()
);

-- A null value is a tombstone. The account row serializes revision allocation
-- with commits, including batches from different devices.
CREATE TABLE IF NOT EXISTS library (
  owner uuid NOT NULL REFERENCES accounts ON DELETE CASCADE,
  collection text NOT NULL CHECK (collection IN ('papers','queries','translations')),
  key text NOT NULL,
  value jsonb,
  revision bigint NOT NULL,
  mutation uuid NOT NULL,
  PRIMARY KEY (owner, collection, key),
  UNIQUE (owner, revision)
);

CREATE TABLE IF NOT EXISTS models (
  owner uuid NOT NULL REFERENCES accounts ON DELETE CASCADE,
  id text NOT NULL,
  label text NOT NULL,
  profile jsonb NOT NULL,
  version integer NOT NULL DEFAULT 1,
  secret jsonb,
  is_default boolean NOT NULL DEFAULT false,
  PRIMARY KEY (owner, id),
  CHECK (profile->>'id' = id)
);
CREATE UNIQUE INDEX IF NOT EXISTS default_model ON models (owner) WHERE is_default;

-- The task is the public projection. No execution or credential fields are
-- copied into it. One execution attempt is current at a time.
CREATE TABLE IF NOT EXISTS jobs (
  id uuid PRIMARY KEY,
  owner uuid NOT NULL REFERENCES accounts ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(),
  paper text,
  upload_id uuid,
  signature text NOT NULL,
  request jsonb NOT NULL,
  profile jsonb NOT NULL,
  model_version integer,
  one_time_key jsonb,
  task jsonb NOT NULL,
  status text GENERATED ALWAYS AS (task->>'status') STORED NOT NULL,
  attempt uuid,
  command text,
  deadline timestamptz,
  previous_usage jsonb,
  tick integer NOT NULL DEFAULT 0,
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(owner, id),
  CHECK ((task->>'id')::uuid = id),
  CHECK (status IN ('queued','running','succeeded','failed','cancelling','cancelled')),
  CHECK (one_time_key IS NULL OR (model_version IS NULL AND status IN ('queued','running','cancelling')))
);
CREATE UNIQUE INDEX IF NOT EXISTS active_submission ON jobs(owner,signature)
  WHERE status IN ('queued','running','cancelling');
CREATE INDEX IF NOT EXISTS timeline ON jobs(owner,created_at DESC,id DESC);
CREATE INDEX IF NOT EXISTS paper_timeline ON jobs(owner,paper,created_at DESC,id DESC);

CREATE TABLE IF NOT EXISTS files (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner uuid NOT NULL REFERENCES accounts ON DELETE CASCADE,
  job uuid,
  kind text NOT NULL CHECK(kind IN ('upload','original','text','monolingual','bilingual','checkpoint')),
  path text UNIQUE,
  label text CHECK (length(label) BETWEEN 1 AND 200),
  sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
  bytes integer NOT NULL CHECK(bytes > 0),
  pages integer,
  responses integer,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz,
  FOREIGN KEY (owner,job) REFERENCES jobs(owner,id) ON DELETE CASCADE,
  UNIQUE(owner,job,kind),
  CHECK ((kind = 'upload') = (job IS NULL))
);
CREATE INDEX IF NOT EXISTS uploads ON files(owner,sha256) WHERE kind='upload';
CREATE INDEX IF NOT EXISTS expiring_files ON files(expires_at) WHERE expires_at IS NOT NULL;

-- The current tick doubles as a transactional outbox. A non-null wake_at is
-- the deadline for this generation to run, even if the producer disappeared.
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS wake_at timestamptz;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS image text;
CREATE INDEX IF NOT EXISTS pending_ticks ON jobs(wake_at) WHERE wake_at IS NOT NULL;
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS revoked_at timestamptz;
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS preferences jsonb NOT NULL DEFAULT '{}';
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS preference_revision integer NOT NULL DEFAULT 0;
ALTER TABLE files ADD COLUMN IF NOT EXISTS origin text;
-- A live recovery point is small and changes frequently. The same file row
-- owns either its bounded payload or a private object, never both.
ALTER TABLE files ADD COLUMN IF NOT EXISTS checkpoint_data bytea CHECK (
  (path IS NOT NULL AND checkpoint_data IS NULL) OR
  (path IS NULL AND kind='checkpoint' AND checkpoint_data IS NOT NULL
    AND responses IS NOT NULL AND responses>0 AND expires_at IS NOT NULL
    AND bytes=octet_length(checkpoint_data) AND bytes<=524288)
);
ALTER TABLE files ALTER COLUMN path DROP NOT NULL;

-- Different submissions can refer to the same active job or verified upload.
-- Keeping a receipt across deletion prevents a late retry from charging twice.
CREATE TABLE IF NOT EXISTS operations (
  owner uuid NOT NULL REFERENCES accounts ON DELETE CASCADE,
  key uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN ('translation','upload')),
  fingerprint text NOT NULL,
  resource uuid,
  PRIMARY KEY(owner,key)
);
-- A resolved negative receipt prevents late arrival of the same POST.
ALTER TABLE operations ALTER COLUMN resource DROP NOT NULL;
COMMIT;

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

CREATE TABLE IF NOT EXISTS files (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  owner uuid NOT NULL REFERENCES accounts ON DELETE CASCADE,
  job uuid,
  kind text NOT NULL CHECK(kind IN ('upload','original','text','monolingual','bilingual','checkpoint')),
  path text,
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

-- A private object may outlive its last committed reference. Keep only
-- its opaque pathname and retry time, even after the account is gone.
CREATE TABLE IF NOT EXISTS pending_file_deletions (
  path text PRIMARY KEY,
  retry_at timestamptz NOT NULL DEFAULT now() + interval '5 minutes'
);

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
-- PostgreSQL locks a relation before checking IF NOT EXISTS on ALTER
-- and CREATE INDEX. Guard even the legacy steps so that reapplying the
-- current schema does not block unrelated traffic during a library rewrite.
DO $upgrade$
DECLARE
  -- Match PostgreSQL 17's pg_get_expr(..., true). The very same predicate
  -- installs or replaces an older check. Never trust the constraint name alone.
  storage constant text := trim(regexp_replace($check$
    num_nonnulls(path, checkpoint_data, text_data) = 1
    AND (checkpoint_data IS NULL OR kind = 'checkpoint'::text AND responses IS NOT NULL
      AND responses > 0 AND expires_at IS NOT NULL AND bytes = octet_length(checkpoint_data)
      AND bytes <= 524288)
    AND (text_data IS NULL OR kind = 'text'::text AND expires_at IS NULL AND responses IS NULL
      AND bytes = octet_length(text_data) AND bytes <= 1048576)
    AND (kind <> 'original'::text OR starts_with(path, ('papers/'::text || owner::text) || '/'::text)
      AND "right"(path, 13) = '/original.pdf'::text)
  $check$, '[[:space:]]+', ' ', 'g'));
BEGIN
  IF (SELECT count(*) FROM pg_attribute WHERE attrelid = 'accounts'::regclass
      AND attname IN ('revoked_at','preferences','preference_revision') AND NOT attisdropped) <> 3 THEN
    LOCK TABLE accounts IN ACCESS EXCLUSIVE MODE NOWAIT;
    ALTER TABLE accounts ADD COLUMN IF NOT EXISTS revoked_at timestamptz;
    ALTER TABLE accounts ADD COLUMN IF NOT EXISTS preferences jsonb NOT NULL DEFAULT '{}';
    ALTER TABLE accounts ADD COLUMN IF NOT EXISTS preference_revision integer NOT NULL DEFAULT 0;
  END IF;
  IF (SELECT count(*) FROM pg_attribute WHERE attrelid = 'jobs'::regclass
      AND attname IN ('wake_at','image','result') AND NOT attisdropped) <> 3 THEN
    LOCK TABLE jobs IN ACCESS EXCLUSIVE MODE NOWAIT;
    -- The current tick doubles as a transactional outbox. A non-null wake_at is
    -- the deadline for this generation to run, even if the producer disappeared.
    ALTER TABLE jobs ADD COLUMN IF NOT EXISTS wake_at timestamptz;
    ALTER TABLE jobs ADD COLUMN IF NOT EXISTS image text;
    -- A bounded inbox for the current attempt only. Settlement consumes it in the
    -- same transaction as publishing the verified files or advancing the segment.
    ALTER TABLE jobs ADD COLUMN IF NOT EXISTS result bytea CHECK (
      result IS NULL OR (attempt IS NOT NULL AND command IS NOT NULL AND
          status IN ('running','cancelling') AND octet_length(result) BETWEEN 2 AND 2097152)
    );
  END IF;
  IF (SELECT count(*) FROM pg_attribute WHERE attrelid = 'files'::regclass
        AND attname IN ('origin','checkpoint_data','text_data') AND NOT attisdropped) <> 3
    OR NOT EXISTS (SELECT FROM pg_attribute WHERE attrelid = 'files'::regclass
        AND attname = 'path' AND NOT attisdropped AND NOT attnotnull)
    OR EXISTS (SELECT FROM pg_constraint WHERE conrelid = 'files'::regclass
        AND conname IN ('files_check1','files_path_key'))
    OR NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid = 'files'::regclass
        AND conname = 'file_storage' AND contype = 'c' AND convalidated
        AND pg_get_expr(conbin, conrelid, true) = storage)
  THEN
    LOCK TABLE files IN ACCESS EXCLUSIVE MODE NOWAIT;
    ALTER TABLE files ADD COLUMN IF NOT EXISTS origin text;
    -- A file is backed by exactly one private object or bounded database value.
    ALTER TABLE files ADD COLUMN IF NOT EXISTS checkpoint_data bytea;
    ALTER TABLE files ADD COLUMN IF NOT EXISTS text_data bytea;
    ALTER TABLE files ALTER COLUMN path DROP NOT NULL;
    ALTER TABLE files DROP CONSTRAINT IF EXISTS files_check1;
    ALTER TABLE files DROP CONSTRAINT IF EXISTS file_storage;
    EXECUTE 'ALTER TABLE files ADD CONSTRAINT file_storage CHECK (' || storage || ')';
    ALTER TABLE files DROP CONSTRAINT IF EXISTS files_path_key;
  END IF;
  -- A resolved negative receipt prevents late arrival of the same POST.
  IF NOT EXISTS (SELECT FROM pg_attribute WHERE attrelid = 'operations'::regclass
      AND attname = 'resource' AND NOT attisdropped AND NOT attnotnull) THEN
    LOCK TABLE operations IN ACCESS EXCLUSIVE MODE NOWAIT;
    ALTER TABLE operations ALTER COLUMN resource DROP NOT NULL;
  END IF;

  IF to_regclass('default_model') IS NULL THEN
    LOCK TABLE models IN SHARE MODE NOWAIT;
    CREATE UNIQUE INDEX IF NOT EXISTS default_model ON models (owner) WHERE is_default;
  END IF;
  IF to_regclass('pending_ticks') IS NULL OR to_regclass('active_submission') IS NULL
     OR to_regclass('timeline') IS NULL OR to_regclass('paper_timeline') IS NULL THEN
    LOCK TABLE jobs IN SHARE MODE NOWAIT;
    CREATE UNIQUE INDEX IF NOT EXISTS active_submission ON jobs(owner,signature)
      WHERE status IN ('queued','running','cancelling');
    CREATE INDEX IF NOT EXISTS timeline ON jobs(owner,created_at DESC,id DESC);
    CREATE INDEX IF NOT EXISTS paper_timeline ON jobs(owner,paper,created_at DESC,id DESC);
    CREATE INDEX IF NOT EXISTS pending_ticks ON jobs(wake_at) WHERE wake_at IS NOT NULL;
  END IF;
  IF to_regclass('file_deletions_due') IS NULL THEN
    LOCK TABLE pending_file_deletions IN SHARE MODE NOWAIT;
    CREATE INDEX file_deletions_due ON pending_file_deletions(retry_at);
  END IF;
  IF to_regclass('uploads') IS NULL OR to_regclass('expiring_files') IS NULL
     OR to_regclass('private_file_path') IS NULL OR to_regclass('original_content') IS NULL
     OR to_regclass('original_leases') IS NULL THEN
    LOCK TABLE files IN SHARE MODE NOWAIT;
    CREATE INDEX IF NOT EXISTS uploads ON files(owner,sha256) WHERE kind='upload';
    CREATE INDEX IF NOT EXISTS expiring_files ON files(expires_at) WHERE expires_at IS NOT NULL;
    -- Only verified originals can have several leases on one private object.
    CREATE UNIQUE INDEX IF NOT EXISTS private_file_path ON files(path) WHERE kind<>'original';
    CREATE INDEX IF NOT EXISTS original_content ON files(owner,sha256,bytes) WHERE kind='original';
    CREATE INDEX IF NOT EXISTS original_leases ON files(owner,path) WHERE kind='original';
  END IF;
END
$upgrade$;

-- Even ADD COLUMN IF NOT EXISTS requests ACCESS EXCLUSIVE on a current
-- table. Check first. A legacy rewrite must never queue behind a reader
-- and then hold up every later sync. Acquire its lock last, until commit.
DO $library_size$
BEGIN
  IF EXISTS (
    SELECT FROM pg_attribute
    WHERE attrelid = 'library'::regclass AND attname = 'payload_bytes' AND NOT attisdropped
  ) THEN
    IF NOT EXISTS (
      SELECT FROM pg_attribute a JOIN pg_attrdef d ON a.attrelid=d.adrelid AND a.attnum=d.adnum
      WHERE a.attrelid = 'library'::regclass AND a.attname = 'payload_bytes'
        AND a.attgenerated = 's' AND NOT a.attnotnull AND a.atttypid = 'integer'::regtype
        AND pg_get_expr(d.adbin, d.adrelid) = 'octet_length((value)::text)'
    ) THEN
      RAISE EXCEPTION 'Unexpected library.payload_bytes definition';
    END IF;
    RETURN;
  END IF;
  LOCK TABLE library IN ACCESS EXCLUSIVE MODE NOWAIT;
  ALTER TABLE library ADD COLUMN payload_bytes integer
    GENERATED ALWAYS AS (octet_length(value::text)) STORED;
END
$library_size$;

-- One live row (including tombstones) per account and mutation. Never
-- acknowledge two different revisions for one edit on a download page.
DO $library_mutation$
BEGIN
  IF to_regclass('library_owner_mutation') IS NULL THEN
    LOCK TABLE library IN SHARE MODE NOWAIT;
    CREATE UNIQUE INDEX library_owner_mutation ON library (owner, mutation);
  ELSIF NOT EXISTS (
    SELECT FROM pg_index
    WHERE indexrelid = 'library_owner_mutation'::regclass
      AND indrelid = 'library'::regclass
      AND indisunique AND indisvalid AND indimmediate AND indpred IS NULL
      AND indnkeyatts = 2 AND indnatts = 2
      AND pg_get_indexdef(indexrelid, 1, true) = 'owner'
      AND pg_get_indexdef(indexrelid, 2, true) = 'mutation'
  ) THEN
    RAISE EXCEPTION 'Unexpected library_owner_mutation definition';
  END IF;
END
$library_mutation$;
COMMIT;

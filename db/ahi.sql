-- Vekâletname tables, applied after gishem's db/schema.sql.
create table mandates (venue_id uuid not null, version int not null, body jsonb not null,
  created_at timestamptz not null default now(), primary key (venue_id, version));
create table v_quotes (id uuid primary key default gen_random_uuid(), venue_id uuid not null,
  mandate_version int not null, request jsonb not null, lines jsonb not null,
  total numeric(10,2) not null, owner_pct numeric, expires_at timestamptz not null,
  created_at timestamptz not null default now());
create table v_orders (id uuid primary key default gen_random_uuid(),
  quote_id uuid not null unique references v_quotes,
  status text not null default 'alindi' check (status in ('alindi','hazirlaniyor','yolda','teslim')),
  note text, created_at timestamptz not null default now());
create table owner_requests (id uuid primary key default gen_random_uuid(), venue_id uuid not null,
  kind text not null check (kind in ('approval','readback')), payload jsonb not null,
  status text not null default 'pending' check (status in ('pending','approved','denied')),
  answer text, created_at timestamptz not null default now(), resolved_at timestamptz);
create table ledger (id bigserial primary key, venue_id uuid not null, kind text not null
  check (kind in ('mandate','decision','text_gate','owner_reply','order')), payload jsonb not null,
  prev_hash text not null, hash text not null, created_at timestamptz not null default now());

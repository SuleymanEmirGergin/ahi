create table kv (
    key text primary key,
    value jsonb not null,
    updated_at timestamptz not null default now()
);

create table venues (
    id uuid primary key default gen_random_uuid(),
    slug text not null unique,
    name text not null,
    kind text not null,
    city text not null,
    timezone text not null default 'Europe/Istanbul',
    languages text[] not null default '{tr,en}',
    status text not null check (status in ('demo', 'pilot', 'live')),
    opening_hours jsonb,
    link_template text,
    product_url text,
    llm_cap_usd numeric,
    notify_email text,
    notice_url text,
    -- HMAC key of the venue's sale notifications (api/hooks.py); the panel role cannot read it
    webhook_secret text
);

create table venue_users (
    id uuid primary key default gen_random_uuid(),
    venue_id uuid not null,
    email text not null unique,  -- stored stripped and lowercased (panel/auth.py)
    role text not null check (role in ('owner', 'operator')),
    password_hash text,  -- scrypt; null until reset-venue-password gives one
    disabled boolean not null default false
);

-- Panel logins. Only the SHA-256 of the session token is stored; closed to the panel role.
create table panel_sessions (
    id uuid primary key default gen_random_uuid(),
    venue_user_id uuid not null,
    venue_id uuid not null,
    token_hash text not null unique,
    expires_at timestamptz not null,
    created_at timestamptz not null default now()
);

create table channels (
    id uuid primary key default gen_random_uuid(),
    venue_id uuid not null,
    kind text not null check (kind in ('web', 'whatsapp')),
    external_id text not null,
    status text not null,
    allowed_origins text[] not null default '{}',
    -- WhatsApp template Content SIDs by 'confirmation:tr' / 'confirmation:en' (set-whatsapp-template)
    templates jsonb not null default '{}'
);

-- a widget key names one channel (api/web.py looks channels up by it)
create unique index channels_external_id on channels (external_id);

create table ticket_types (
    id uuid primary key default gen_random_uuid(),
    venue_id uuid not null,
    code text not null,
    name text not null,
    name_en text,
    age_rule text,
    description text,
    unique (venue_id, code)
);

create table sessions (
    id uuid primary key default gen_random_uuid(),
    venue_id uuid not null,
    starts_at timestamptz not null,
    capacity int,
    remaining int,
    source text not null check (source in ('manual', 'csv', 'adapter')),
    removed_at timestamptz  -- a venue file dropped it but a quote still points at it: not bookable
);

create table price_rules (
    id uuid primary key default gen_random_uuid(),
    venue_id uuid not null,
    ticket_type_id uuid not null,
    day_type text not null default 'any' check (day_type in ('any', 'weekday', 'weekend')),
    customer_group text not null default 'any',
    channel text not null default 'any' check (channel in ('any', 'online', 'box_office')),
    min_group_size int not null default 1,
    combo_code text,
    price numeric(10,2) not null,
    currency text not null default 'TRY',
    valid_from date not null,
    valid_to date
);

create table knowledge (
    id uuid primary key default gen_random_uuid(),
    venue_id uuid not null,
    topic text not null,
    body text not null
);

create table conversations (
    id uuid primary key default gen_random_uuid(),
    venue_id uuid not null,
    channel_id uuid not null,
    customer_key text not null,
    lang text,
    last_inbound_at timestamptz not null,
    created_at timestamptz not null default now(),
    unique (venue_id, channel_id, customer_key)
);

create table messages (
    id uuid primary key default gen_random_uuid(),
    venue_id uuid not null,
    conversation_id uuid not null,
    direction text not null check (direction in ('in', 'out')),
    external_id text,
    text text not null,
    intent text,
    template_name text,  -- the template an outbound WhatsApp message went out as
    staff_user_id uuid,  -- the panel user who wrote a staff reply
    created_at timestamptz not null default now(),
    unique (venue_id, conversation_id, external_id)
);

-- The only place a WhatsApp number is kept; the sender resolves customer_key to it.
create table wa_contacts (
    venue_id uuid not null,
    customer_key text not null,
    address text not null,
    updated_at timestamptz not null default now(),
    primary key (venue_id, customer_key)
);

create table consents (
    venue_id uuid not null,
    customer_key text not null,
    channel_kind text not null,
    state text not null check (state in ('open', 'closed')),
    source_message_id uuid not null,
    primary key (venue_id, customer_key, channel_kind)
);

create table quotes (
    id uuid primary key default gen_random_uuid(),
    venue_id uuid not null,
    conversation_id uuid not null,
    visit_date date not null,
    session_id uuid,
    lines jsonb not null,
    total numeric(10,2) not null,
    currency text not null,
    expires_at timestamptz not null,
    created_at timestamptz not null default now()
);

create table payment_links (
    id uuid primary key default gen_random_uuid(),
    venue_id uuid not null,
    quote_id uuid not null unique,
    kind text not null default 'venue_page' check (kind in ('venue_page', 'paytr')),
    url text not null,
    ref text not null unique,
    status text not null default 'sent' check (status in ('sent', 'paid')),
    notification_id text,
    created_at timestamptz not null default now()  -- when the link was sent
);

create table orders (
    id uuid primary key default gen_random_uuid(),
    venue_id uuid not null,
    quote_id uuid not null unique,
    yes_message_id uuid not null,
    payment_status text not null default 'pending',
    match_source text check (match_source in ('notification', 'report')),
    amount numeric(10,2),  -- the quote's total, which a sale notification must match
    paid_at timestamptz
);

-- Every signed sale notification once, with what it did (orders.apply_sale).
create table sale_notifications (
    id uuid primary key default gen_random_uuid(),
    venue_id uuid not null,
    notification_id text not null,
    ref text not null,
    payload jsonb not null,
    verdict text not null
        check (verdict in ('paid', 'unknown_ref', 'amount_mismatch', 'already_paid',
                           'ignored_status')),
    created_at timestamptz not null default now(),
    unique (venue_id, notification_id)
);

create table handoffs (
    id uuid primary key default gen_random_uuid(),
    venue_id uuid not null,
    conversation_id uuid not null,
    reason text not null,
    brief text not null,
    notify_channel text not null,
    assignee text,
    status text not null check (status in ('open', 'released')),
    silence_until timestamptz not null,
    created_at timestamptz not null default now()
);

create table gate_log (
    id bigserial primary key,
    venue_id uuid not null,
    conversation_id uuid not null,
    action_kind text not null,
    verdict text not null check (verdict in ('approved', 'denied')),
    rule text,
    reason text,
    prev_hash text not null,
    hash text not null,
    created_at timestamptz not null default now()
);

create table outbox (
    id uuid primary key default gen_random_uuid(),
    venue_id uuid not null,
    conversation_id uuid not null,
    action_kind text not null,
    idem_key text not null unique,
    body jsonb not null,
    body_hash text not null,
    status text not null default 'pending' check (status in ('pending', 'done', 'denied', 'dead')),
    attempts int not null default 0,
    next_attempt_at timestamptz not null default now(),
    lease_until timestamptz,
    last_error text,
    created_at timestamptz not null default now()
);

create table llm_calls (
    id bigserial primary key,
    venue_id uuid not null,
    role text not null,
    model text not null,
    tokens_in int not null,
    tokens_out int not null,
    tokens_cache_read int not null default 0,
    tokens_cache_write int not null default 0,
    duration_ms int not null,
    cost_usd numeric(10,6) not null,
    request_id text,
    error text,
    created_at timestamptz not null default now()
);

-- The booking fields a conversation has stated so far; deleted once the link is sent.
create table booking_drafts (
    venue_id uuid not null,
    conversation_id uuid primary key,
    fields jsonb not null,
    updated_at timestamptz not null
);

-- venue_id is null before a venue exists: the only table outside the per-venue rule.
-- The landing form; ip_hash is the salted hash of the visitor's IP, never the IP itself.
create table pilot_applications (
    id uuid primary key default gen_random_uuid(),
    venue_id uuid,
    kind text not null check (kind in ('pilot', 'waitlist')),
    venue_name text not null,
    venue_kind text not null,
    monthly_tickets text not null,
    ticket_system text not null,
    contact_name text not null,
    contact text not null,
    notice_version text not null,
    ip_hash text not null,
    created_at timestamptz not null default now()
);

-- Katip's morning report: one row per venue and local day, never customer text.
create table daily_reports (
    id uuid primary key default gen_random_uuid(),
    venue_id uuid not null,
    day date not null,
    status text not null check (status in ('building', 'ready')),
    stats jsonb not null default '{}',
    unanswered int not null default 0,
    questions jsonb,  -- null: not grouped (no model answer); never customer text
    created_at timestamptz not null default now(),
    unique (venue_id, day)
);

-- Row level security: the panel role sees only its own venue (set app.venue_id per
-- connection). The worker connects as the table owner and is not subject to the policies.
-- Only when missing: CREATE ROLE needs CREATEROLE even if the role exists, so a deploy user
-- without it works once an admin has created the role.
do $$ begin
    if not exists (select 1 from pg_roles where rolname = 'gishem_panel') then
        create role gishem_panel nologin;
    end if;
exception when duplicate_object then null;
end $$;

grant usage on schema public to gishem_panel;
grant select on all tables in schema public to gishem_panel;
-- No RLS on these two, so the panel must not read them at all.
revoke select on kv, pilot_applications from gishem_panel;
-- Raw notifications from outside systems: closed to the panel role (F2 plan).
revoke select on sale_notifications from gishem_panel;
-- Session tokens: closed to the panel role (F2 plan).
revoke select on panel_sessions from gishem_panel;
-- Every column but the secrets: the webhook key and the password hash. migrations.sql ends with
-- the same grant, so a column added there later is readable too.
do $$
declare
    t text;
    hidden text;
begin
    for t, hidden in values ('venues', 'webhook_secret'), ('venue_users', 'password_hash') loop
        execute format('revoke select on %I from gishem_panel', t);
        execute (select format('grant select (%s) on %I to gishem_panel',
                               string_agg(quote_ident(column_name), ', '), t)
                 from information_schema.columns
                 where table_schema = 'public' and table_name = t and column_name <> hidden);
    end loop;
end $$;
-- The API switches to the panel role for panel reads (panel/auth.py panel_conn).
grant gishem_panel to current_user;

do $$
declare
    t text;
    col text;
begin
    for t, col in
        select table_name, case when table_name = 'venues' then 'id' else 'venue_id' end
        from information_schema.columns
        where table_schema = 'public' and column_name in ('id', 'venue_id')
          and table_name not in ('kv', 'pilot_applications')
          and (column_name = 'venue_id' or table_name = 'venues')
    loop
        execute format('alter table %I enable row level security', t);
        execute format(
            'create policy venue_isolation on %I for select to gishem_panel '
            'using (%I = current_setting(''app.venue_id'', true)::uuid)', t, col);
    end loop;
end $$;

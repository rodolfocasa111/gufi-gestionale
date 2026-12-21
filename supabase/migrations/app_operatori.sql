-- Tabelle di servizio dell'app operatori. Accessibili solo dalla funzione "app-operatori".
create table if not exists public.app_sessioni (
  token_hash text primary key,
  id_guardia text not null,
  impronta_password text not null,
  scade timestamptz not null,
  creata timestamptz not null default now()
);
create table if not exists public.app_accessi_falliti (
  id bigint generated always as identity primary key,
  cognome text not null,
  ip text not null,
  quando timestamptz not null default now()
);
create index if not exists app_accessi_falliti_quando on public.app_accessi_falliti (quando);

alter table public.app_sessioni enable row level security;
alter table public.app_accessi_falliti enable row level security;
revoke all on public.app_sessioni, public.app_accessi_falliti from anon, authenticated;

-- Controllo durante il turno. Nasce SPENTO: si accende dal gestionale.
create table if not exists public.app_impostazioni (
  id int primary key default 1 check (id = 1),
  attivo boolean not null default false,
  minuti_controllo int not null default 120 check (minuti_controllo between 15 and 720),
  minuti_risposta int not null default 30 check (minuti_risposta between 5 and 240),
  raggio_metri int not null default 500 check (raggio_metri between 50 and 20000),
  giorni_conservazione int not null default 30 check (giorni_conservazione between 1 and 180),
  check (minuti_risposta <= minuti_controllo)
);
insert into public.app_impostazioni (id) values (1) on conflict do nothing;

-- Presa visione dell'informativa sulla posizione, per operatore.
create table if not exists public.app_informativa (
  id_guardia text primary key,
  letta timestamptz not null default now()
);
-- Punto di riferimento di ogni postazione. Se manca si usa la posizione dell'entrata.
create table if not exists public.app_luoghi (
  id_postazione text primary key,
  lat double precision not null check (lat between -90 and 90),
  lon double precision not null check (lon between -180 and 180),
  raggio_metri int check (raggio_metri between 50 and 20000) -- vuoto: vale quello generale
);
create table if not exists public.app_posizioni (
  id bigint generated always as identity primary key,
  id_turno text not null,
  id_guardia text not null,
  quando timestamptz not null,
  lat double precision not null,
  lon double precision not null,
  precisione int not null,
  distanza int,
  simulata boolean not null default false, -- posizione falsificata da un'altra app (la segnala solo l'app nativa)
  unique (id_turno, quando)
);
create index if not exists app_posizioni_quando on public.app_posizioni (quando);
-- Verifiche di presenza eseguite: la numero N è dovuta N x minuti_controllo dopo l'entrata.
create table if not exists public.app_controlli (
  id_turno text not null,
  numero int not null,
  id_guardia text not null,
  quando timestamptz not null default now(),
  foto text not null,
  gps text not null,
  distanza int,
  primary key (id_turno, numero)
);

alter table public.app_impostazioni enable row level security;
alter table public.app_informativa enable row level security;
alter table public.app_luoghi enable row level security;
alter table public.app_posizioni enable row level security;
alter table public.app_controlli enable row level security;
revoke all on public.app_impostazioni, public.app_informativa, public.app_luoghi, public.app_posizioni, public.app_controlli from anon, authenticated;
grant select, insert, update, delete on public.app_impostazioni, public.app_informativa, public.app_luoghi, public.app_posizioni, public.app_controlli to service_role;

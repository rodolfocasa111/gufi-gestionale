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

-- Chiusura del database: dopo questo script solo la chiave segreta (service role) legge e scrive.
-- PRIMA di eseguirlo il gestionale deve già usare la chiave segreta in SUPABASE_KEY, altrimenti si blocca.
begin;

alter table public.dipendenti enable row level security;
alter table public.postazioni enable row level security;
alter table public.turni enable row level security;
alter table public.audit_log enable row level security;

revoke all on public.dipendenti, public.postazioni, public.turni, public.audit_log from anon, authenticated;
alter default privileges in schema public revoke all on tables from anon, authenticated;

-- Storage: niente elenco, caricamento o sovrascrittura delle foto con la chiave pubblica.
-- Il bucket resta pubblico: i link già salvati nei turni continuano ad aprirsi.
drop policy if exists "Permetti lettura foto a tutti" on storage.objects;
drop policy if exists "Permetti aggiornamento foto a tutti" on storage.objects;
drop policy if exists "Permetti caricamento foto a tutti" on storage.objects;

commit;

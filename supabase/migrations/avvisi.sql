-- Notifiche ai responsabili. Un controllo al minuto trova ritardi, uscite anticipate, posizioni
-- sospette e novità del registro; la funzione "avvisi" le manda ai telefoni iscritti.
create extension if not exists pg_cron;
create extension if not exists pg_net;

create table if not exists public.app_avvisi_impostazioni (
  id int primary key default 1 check (id = 1),
  minuti_primo int not null default 15 check (minuti_primo between 1 and 240),
  minuti_secondo int not null default 30 check (minuti_secondo between 2 and 480),
  minuti_anticipo int not null default 60 check (minuti_anticipo between 5 and 480),
  dal timestamptz not null default now(),
  ultimo_log bigint not null default 0,
  segreto text not null default encode(extensions.gen_random_bytes(32), 'hex'),
  vapid jsonb, -- chiavi delle notifiche, create dalla funzione al primo uso
  check (minuti_primo < minuti_secondo)
);
insert into public.app_avvisi_impostazioni (id) values (1) on conflict do nothing;

create table if not exists public.app_avvisi_codici (
  codice_hash text primary key,
  responsabile text not null,
  scade timestamptz not null
);
create table if not exists public.app_avvisi_iscritti (
  id bigint generated always as identity primary key,
  responsabile text not null,
  endpoint text not null unique,
  p256dh text not null,
  auth text not null,
  tutto boolean not null default false, -- anche timbrature e modifiche, non solo le urgenze
  token_hash text not null unique,
  creato timestamptz not null default now()
);
create table if not exists public.app_avvisi (
  id bigint generated always as identity primary key,
  chiave text not null unique, -- impedisce di mandare due volte lo stesso avviso
  tipo text not null check (tipo in ('urgente', 'normale', 'riepilogo')),
  titolo text not null,
  testo text not null,
  quando timestamptz not null default now(),
  inviato timestamptz
);
create index if not exists app_avvisi_da_inviare on public.app_avvisi (id) where inviato is null;

alter table public.app_avvisi_impostazioni enable row level security;
alter table public.app_avvisi_codici enable row level security;
alter table public.app_avvisi_iscritti enable row level security;
alter table public.app_avvisi enable row level security;
revoke all on public.app_avvisi_impostazioni, public.app_avvisi_codici, public.app_avvisi_iscritti, public.app_avvisi from anon, authenticated;

-- Data e ora scritte a mano ("24/12/2026" con "17.00", "19,00", "24:00") in un momento preciso. Null se illeggibili.
create or replace function public.app_avvisi_momento(giorno text, ora text) returns timestamptz
language plpgsql stable set search_path = '' as $$
declare p text[] := regexp_match(trim(ora), '^(\d{1,2})(?:[:.,](\d{2}))?(?:[:.,]\d{2})?$');
begin
  if p is null or trim(giorno) !~ '^\d{1,2}/\d{1,2}/\d{4}$' or p[1]::int > 24 or coalesce(p[2], '0')::int > 59 then
    return null;
  end if;
  return (to_date(trim(giorno), 'DD/MM/YYYY')::timestamp + make_interval(hours => p[1]::int, mins => coalesce(p[2], '0')::int)) at time zone 'Europe/Rome';
exception when others then
  return null;
end $$;

create or replace function public.app_avvisi_controlla(adesso timestamptz default now()) returns int
language plpgsql security definer set search_path = '' as $$
declare
  imp public.app_avvisi_impostazioni;
  ultimo bigint;
  da_inviare int;
  roma timestamp := adesso at time zone 'Europe/Rome';
begin
  select * into imp from public.app_avvisi_impostazioni where id = 1 for update;
  select coalesce(max(id), 0) into ultimo from public.audit_log;
  if not exists (select 1 from public.app_avvisi_iscritti) then
    -- Nessun telefono collegato: si riparte da adesso, senza arretrati
    update public.app_avvisi_impostazioni set dal = adesso, ultimo_log = ultimo where id = 1;
    return 0;
  end if;

  create temp table if not exists _turni (
    id_turno text, id_guardia text, chi text, dove text, ini timestamptz, fine timestamptz, entrata text, uscita timestamptz
  ) on commit drop;
  truncate pg_temp._turni;
  insert into pg_temp._turni
  select t.id_turno, trim(t.id_guardia), coalesce(nullif(trim(d.cognome || ' ' || coalesce(d.nome, '')), ''), nullif(trim(t.cognome_guardia), ''), t.id_guardia),
         coalesce(nullif(trim(p.nome_cliente), ''), t.id_postazione), m.ini,
         case when m.fine <= m.ini then m.fine + interval '1 day' else m.fine end,
         case when trim(t.check_in_effettivo) in ('', 'None') then null else t.check_in_effettivo end,
         public.app_avvisi_momento(split_part(trim(t.check_out_effettivo), ' ', 1), split_part(trim(t.check_out_effettivo), ' ', 2))
  from public.turni t
  cross join lateral (select public.app_avvisi_momento(t.data, t.ora_inizio_prevista) ini, public.app_avvisi_momento(t.data, t.ora_fine_prevista) fine) m
  left join lateral (select cognome, nome from public.dipendenti where trim(id_guardia) = trim(t.id_guardia) limit 1) d on true
  left join lateral (select nome_cliente from public.postazioni where trim(id_postazione) = trim(t.id_postazione) limit 1) p on true
  where m.ini between adesso - interval '3 days' and adesso;

  -- Entrata mancante: secondo avviso se è già passato il secondo limite, altrimenti il primo
  insert into public.app_avvisi (chiave, tipo, titolo, testo, quando)
  select concat_ws(':', case when tardi then 'entrata2' else 'entrata1' end, id_turno, id_guardia, extract(epoch from ini)::bigint), 'urgente',
         case when tardi then '🔴 Ancora assente: ' else '🟠 Entrata mancante: ' end || chi,
         dove || ', turno delle ' || to_char(ini at time zone 'Europe/Rome', 'HH24:MI') || '. Nessuna entrata dopo ' ||
         case when tardi then imp.minuti_secondo else imp.minuti_primo end || ' minuti.', adesso
  from (select *, adesso >= ini + make_interval(mins => imp.minuti_secondo) as tardi from pg_temp._turni) t
  where entrata is null and ini >= imp.dal and adesso >= ini + make_interval(mins => imp.minuti_primo) and (fine is null or adesso < fine)
  on conflict (chiave) do nothing;

  -- Chi era stato segnalato assente ha poi timbrato
  insert into public.app_avvisi (chiave, tipo, titolo, testo, quando)
  select concat_ws(':', 'arrivo', id_turno, id_guardia, extract(epoch from ini)::bigint), 'urgente', '🟢 Arrivato in ritardo: ' || chi,
         dove || ', turno delle ' || to_char(ini at time zone 'Europe/Rome', 'HH24:MI') || '. Entrata ' || entrata || '.', adesso
  from pg_temp._turni t
  where entrata is not null and exists (
    select 1 from public.app_avvisi a
    where a.chiave in (concat_ws(':', 'entrata1', t.id_turno, t.id_guardia, extract(epoch from t.ini)::bigint),
                       concat_ws(':', 'entrata2', t.id_turno, t.id_guardia, extract(epoch from t.ini)::bigint)))
  on conflict (chiave) do nothing;

  insert into public.app_avvisi (chiave, tipo, titolo, testo, quando)
  select concat_ws(':', 'uscita', id_turno, extract(epoch from uscita)::bigint), 'urgente', '🟠 Uscita anticipata: ' || chi,
         dove || ', uscita alle ' || to_char(uscita at time zone 'Europe/Rome', 'HH24:MI') || ' invece delle ' || to_char(fine at time zone 'Europe/Rome', 'HH24:MI') || '.', adesso
  from pg_temp._turni
  where uscita between imp.dal and adesso and uscita < fine - make_interval(mins => imp.minuti_anticipo)
  on conflict (chiave) do nothing;

  -- Posizioni sospette, solo se il controllo durante il turno è acceso
  insert into public.app_avvisi (chiave, tipo, titolo, testo, quando)
  select concat_ws(':', case when s.simulata then 'falsa' else 'lontano' end, s.id_turno), 'urgente',
         case when s.simulata then '🔴 Posizione falsificata: ' else '🟠 Lontano dalla postazione: ' end || t.chi,
         t.dove || case when s.simulata then '. Il telefono usa un''app che finge la posizione.' else ', a circa ' || s.distanza || ' metri.' end, adesso
  from (
    select o.id_turno, o.simulata, max(o.distanza) as distanza
    from public.app_posizioni o
    join public.turni t on t.id_turno = o.id_turno
    left join public.app_luoghi l on trim(l.id_postazione) = trim(t.id_postazione)
    cross join (select attivo, raggio_metri from public.app_impostazioni where id = 1) g
    where g.attivo and o.quando > greatest(imp.dal, adesso - interval '1 hour')
      and (o.simulata or o.distanza - o.precisione > coalesce(l.raggio_metri, g.raggio_metri))
    group by 1, 2
  ) s join pg_temp._turni t on t.id_turno = s.id_turno
  on conflict (chiave) do nothing;

  -- Tutto il resto dal registro: una notifica per persona e tipo di operazione, non una per riga
  insert into public.app_avvisi (chiave, tipo, titolo, testo, quando)
  select 'log:' || max(id), 'normale',
         case azione when 'TIMBRATURA_CHECKIN' then 'Entrata' when 'TIMBRATURA_CHECKOUT' then 'Uscita' when 'CREAZIONE_TURNO' then 'Turni creati'
           when 'MODIFICA_TURNI' then 'Turni modificati' when 'CANCELLAZIONE_TURNI' then 'Turni eliminati'
           else initcap(replace(azione, '_', ' ')) end || ': ' || trim(split_part(autore, '(', 1)),
         left(case when count(*) > 1 then count(*) || ' operazioni. ' else '' end || string_agg(regexp_replace(dettagli, '^Turno T\d+ - ', ''), '; ' order by id), 300), adesso
  from public.audit_log
  where id > imp.ultimo_log and id <= ultimo and azione not in ('LOGIN_DIPENDENTE', 'LOGIN_ADMIN', 'LOGOUT')
  group by autore, azione
  on conflict (chiave) do nothing;
  update public.app_avvisi_impostazioni set ultimo_log = ultimo where id = 1;

  -- Riepilogo delle ultime 24 ore, dalle 8 di mattina
  if roma::time between '08:00' and '08:30' and imp.dal < adesso - interval '12 hours' then
    insert into public.app_avvisi (chiave, tipo, titolo, testo, quando)
    select 'riepilogo:' || roma::date, 'riepilogo', '🦉 Riepilogo di ieri',
           (select count(*) from public.app_avvisi where tipo = 'urgente' and quando > adesso - interval '1 day') || ' avvisi urgenti, ' ||
           count(*) filter (where azione = 'TIMBRATURA_CHECKIN') || ' entrate, ' || count(*) filter (where azione = 'TIMBRATURA_CHECKOUT') || ' uscite. Operazioni sui turni: ' ||
           count(*) filter (where azione = 'CREAZIONE_TURNO') || ' creazioni, ' || count(*) filter (where azione = 'MODIFICA_TURNI') || ' modifiche, ' ||
           count(*) filter (where azione = 'CANCELLAZIONE_TURNI') || ' eliminazioni.', adesso
    from public.audit_log where created_at > adesso - interval '1 day' and created_at <= adesso
    on conflict (chiave) do nothing;
  end if;

  delete from public.app_avvisi where quando < adesso - interval '60 days';
  delete from public.app_avvisi_codici where scade < adesso;

  select count(*) into da_inviare from public.app_avvisi where inviato is null;
  if da_inviare > 0 then
    perform net.http_post(
      url := 'https://sgrawiiemiibcwgdehxe.supabase.co/functions/v1/avvisi',
      headers := jsonb_build_object('Content-Type', 'application/json', 'x-avvisi-segreto', imp.segreto),
      body := '{"azione":"invia"}'::jsonb, timeout_milliseconds := 30000);
  end if;
  return da_inviare;
end $$;
revoke all on function public.app_avvisi_controlla(timestamptz) from public, anon, authenticated;
revoke all on function public.app_avvisi_momento(text, text) from public, anon, authenticated;

select cron.schedule('avvisi-responsabili', '* * * * *', 'select public.app_avvisi_controlla()');

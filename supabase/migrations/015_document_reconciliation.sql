begin;
-- Persist only the reviewed structured rows; never retain the uploaded PDF.
create table public.finance_statement_links (
 owner_id uuid not null references public.finance_profiles(owner_id),
 account_id text not null,
 row_key text not null check(row_key ~ '^[0-9a-f]{64}$'),
 journal_id text not null,
 row_data jsonb not null,
 action text not null check(action in ('import','import_distinct','link','correct')),
 created_at timestamptz not null default now(),
 primary key(owner_id,account_id,row_key),
 unique(owner_id,journal_id),
 foreign key(owner_id,account_id) references public.finance_accounts(owner_id,account_id),
 foreign key(owner_id,journal_id) references public.finance_journals(owner_id,journal_id)
);
alter table public.finance_statement_links enable row level security;
revoke all on public.finance_statement_links from public,anon,authenticated,service_role;
grant select on public.finance_statement_links to authenticated,service_role;
create policy owner_read on public.finance_statement_links for select to authenticated using(owner_id=auth.uid());
create function public.finance_statement_history(p_owner uuid) returns jsonb
language sql stable security definer set search_path='' as $$
 select coalesce(jsonb_agg(to_jsonb(s)-'owner_id' order by account_id,row_key),'[]'::jsonb) from public.finance_statement_links s where owner_id=p_owner
$$;
create function public.finance_statement_confirm(p_owner uuid,p_expected jsonb,p_history jsonb,p_account text,p_actions jsonb) returns jsonb
language plpgsql security definer set search_path='' as $$
declare x jsonb; r jsonb; act text; k text; jid text; key text; amt numeric; at_time timestamptz; opdate date; desc_text text; old public.finance_journals%rowtype; res jsonb; imported int:=0; linked int:=0; corrected int:=0; imported_ids text[]:=array[]::text[];
begin
 perform 1 from public.finance_profiles where owner_id=p_owner for update;
 if not found then raise exception 'unknown profile'; end if;
 if public.finance_snapshot(p_owner) is distinct from p_expected or public.finance_statement_history(p_owner) is distinct from p_history then raise exception 'stale statement preview' using errcode='40001'; end if;
 if not exists(select 1 from public.finance_accounts where owner_id=p_owner and account_id=p_account and kind='liability' and lower(institution) in ('nu','santander')) then raise exception 'invalid card'; end if;
 if jsonb_typeof(p_actions) is distinct from 'array' or jsonb_array_length(p_actions) not between 1 and 500 then raise exception 'invalid actions'; end if;
 for x in select value from jsonb_array_elements(p_actions) loop
  r:=x->'row'; act:=x->>'action'; k:=r->>'kind'; jid:=x->>'journal_id'; key:=x->>'row_key'; amt:=(r->>'amount')::numeric; opdate:=(r->>'date')::date; at_time:=(x->>'at')::timestamptz; desc_text:=trim(r->>'description');
  if coalesce(key,'') !~ '^[0-9a-f]{64}$' or coalesce(length(desc_text),0) not between 1 and 200 or amt is null or not (amt>0 and amt<=999999999999.99 and amt=round(amt,2)) or opdate is null or opdate<=(select (activated_at at time zone 'America/Mexico_City')::date from public.finance_profiles where owner_id=p_owner) or opdate>(now() at time zone 'America/Mexico_City')::date or at_time is distinct from (opdate::timestamp at time zone 'America/Mexico_City') then raise exception 'invalid statement row'; end if;
  if act in ('import','import_distinct') then
   if k is distinct from 'expense' or jid is distinct from 'statement:'||key then raise exception 'only missing expenses may be imported'; end if;
   if act='import' and exists(select 1 from public.finance_journals j join public.finance_entries e using(owner_id,journal_id) where j.owner_id=p_owner and j.kind='expense' and e.account_id=p_account and e.credit=amt and abs((j.occurred_at at time zone 'America/Mexico_City')::date-opdate)<=3 and not exists(select 1 from public.finance_corrections c where c.owner_id=j.owner_id and c.original_id=j.journal_id) and not (j.journal_id=any(imported_ids))) then raise exception 'possible duplicate expense'; end if;
   perform public.finance_reconciliation_guard(p_owner,at_time,'@expense',p_account);
   perform public.finance_post_journal(p_owner,jid,'expense',at_time,'@expense',p_account,amt,desc_text);
   imported_ids:=array_append(imported_ids,jid);
   imported:=imported+1;
  elsif act in ('link','correct') then
   select * into old from public.finance_journals where owner_id=p_owner and journal_id=jid;
   if not found or k not in ('expense','card_payment') or old.kind is distinct from k or abs((old.occurred_at at time zone 'America/Mexico_City')::date-opdate)>3 or exists(select 1 from public.finance_corrections where owner_id=p_owner and original_id=jid) then raise exception 'invalid candidate'; end if;
   if exists(select 1 from public.finance_statement_links where owner_id=p_owner and journal_id=jid) then raise exception 'candidate already linked'; end if;
   if not exists(select 1 from public.finance_entries e where e.owner_id=p_owner and e.journal_id=jid and e.account_id=p_account and ((k='expense' and e.credit>0 and (act='correct' or e.credit=amt)) or (k='card_payment' and e.debit=amt and act='link'))) then raise exception 'candidate amount or account mismatch'; end if;
   if act='correct' then
    if k is distinct from 'expense' then raise exception 'only expense corrections supported'; end if;
    -- Reuse the audited reversal/replacement writer, preserving the original date and description.
    res:=public.finance_reconciliation_write(p_owner,public.finance_snapshot(p_owner),(x->>'correction_id')::uuid,jsonb_build_object('action','correct','reason','Conciliación de estado de cuenta','journal_id',jid,'journal',jsonb_build_object('kind','expense','at',old.occurred_at,'debit','@expense','credit',p_account,'amount',amt::text,'description',old.description)));
    jid:=res->>'replacement'; corrected:=corrected+1;
   else linked:=linked+1;
   end if;
  else raise exception 'invalid statement action'; end if;
  insert into public.finance_statement_links(owner_id,account_id,row_key,journal_id,row_data,action) values(p_owner,p_account,key,jid,r,act);
 end loop;
 return jsonb_build_object('imported',imported,'linked',linked,'corrected',corrected);
end $$;
revoke all on function public.finance_statement_history(uuid),public.finance_statement_confirm(uuid,jsonb,jsonb,text,jsonb) from public,anon,authenticated,service_role;
grant execute on function public.finance_statement_history(uuid),public.finance_statement_confirm(uuid,jsonb,jsonb,text,jsonb) to service_role;
create or replace function public.finance_gmail_context(p_owner uuid) returns jsonb
language sql stable security definer set search_path='' as $$
 select jsonb_build_object('snapshot',public.finance_snapshot(p_owner),'settings',coalesce((select settings from public.finance_setup_settings where owner_id=p_owner),'{}'::jsonb),'checkpoints',public.finance_yield_checkpoints(p_owner),'statement_history',public.finance_statement_history(p_owner))
$$;
create or replace function public.finance_post_manual(p_owner uuid,p_id text,p_kind text,p_at timestamptz,p_debit text,p_credit text,p_amount numeric,p_description text) returns text
language plpgsql security definer set search_path='' as $$
begin
 perform 1 from public.finance_profiles where owner_id=p_owner for update;
 if not found then raise exception 'unknown profile'; end if;
 if p_id is null or p_id !~ '^manual:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' or coalesce(p_kind,'') not in ('expense','income','transfer','card_payment') or p_at is null or p_at>now() or coalesce(length(trim(p_description)),0) not between 1 and 200 then raise exception 'invalid manual movement'; end if;
 -- Exact replay delegates to the existing strict journal equality check.
 if exists(select 1 from public.finance_journals where owner_id=p_owner and journal_id=p_id) then
  return public.finance_post_journal(p_owner,p_id,p_kind,p_at,p_debit,p_credit,p_amount,p_description);
 end if;
 if p_kind='card_payment' and not exists(select 1 from public.finance_accounts where owner_id=p_owner and account_id=p_debit and payment_account=p_credit and kind='liability') then raise exception 'wrong payment account'; end if;
 if exists(select 1 from public.finance_yield_reconciliations where owner_id=p_owner and account_id in (p_debit,p_credit) and through >= (p_at at time zone 'America/Mexico_City')::date) then raise exception 'period reconciled'; end if;
 -- Do not silently duplicate an expense already reconciled from a statement.
 if p_kind='expense' and exists(
  select 1 from public.finance_statement_links s where s.owner_id=p_owner and s.account_id=p_credit and s.row_data->>'kind'='expense' and (s.row_data->>'amount')::numeric=p_amount and abs((s.row_data->>'date')::date-(p_at at time zone 'America/Mexico_City')::date)<=3
 ) then raise exception 'possible statement duplicate'; end if;
 -- A matching imported movement is not silently counted twice.
 if exists(select 1 from public.finance_journals j join public.finance_entries d using(owner_id,journal_id) join public.finance_entries c using(owner_id,journal_id) where j.owner_id=p_owner and j.journal_id like 'email:%' and j.kind=p_kind and abs(extract(epoch from j.occurred_at-p_at))<=86400 and d.account_id=p_debit and d.debit=p_amount and c.account_id=p_credit and c.credit=p_amount) then raise exception 'possible imported duplicate'; end if;
 return public.finance_post_journal(p_owner,p_id,p_kind,p_at,p_debit,p_credit,p_amount,p_description);
end $$;
commit;

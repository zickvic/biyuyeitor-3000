begin;
alter table public.finance_journals drop constraint finance_journals_kind_check;
alter table public.finance_journals add constraint finance_journals_kind_check check(kind in ('opening','expense','income','yield','transfer','card_payment','adjustment','reversal'));
alter table public.finance_email_events drop constraint finance_email_events_status_check;
alter table public.finance_email_events add constraint finance_email_events_status_check check(status in ('review','historical','posted','discarded'));
create table public.finance_corrections (
 owner_id uuid not null, original_id text not null, reversal_id text not null, replacement_id text,
 primary key(owner_id,original_id), unique(owner_id,reversal_id), unique(owner_id,replacement_id),
 foreign key(owner_id,original_id) references public.finance_journals(owner_id,journal_id),
 foreign key(owner_id,reversal_id) references public.finance_journals(owner_id,journal_id),
 foreign key(owner_id,replacement_id) references public.finance_journals(owner_id,journal_id)
);
create table public.finance_reconciliation_audit (
 owner_id uuid not null references public.finance_profiles(owner_id), request_id uuid not null,
 action text not null, command jsonb not null, result jsonb not null, created_at timestamptz not null default now(),
 primary key(owner_id,request_id)
);
do $$ declare t text; begin
 foreach t in array array['finance_corrections','finance_reconciliation_audit'] loop
 execute format('alter table public.%I enable row level security',t);
 execute format('revoke all on public.%I from public,anon,authenticated,service_role',t);
 execute format('grant select on public.%I to authenticated,service_role',t);
 execute format('create policy owner_read on public.%I for select to authenticated using (owner_id=auth.uid())',t);
 end loop;
end $$;
create or replace function public.finance_snapshot(p_owner uuid) returns jsonb
language sql stable security definer set search_path='' as $$
 select jsonb_build_object('profile',(select to_jsonb(p) from public.finance_profiles p where owner_id=p_owner),
 'accounts',coalesce((select jsonb_agg(to_jsonb(a) order by account_id) from public.finance_accounts a where owner_id=p_owner),'[]'::jsonb),
 'journals',coalesce((select jsonb_agg(to_jsonb(j) order by journal_id) from public.finance_journals j where owner_id=p_owner),'[]'::jsonb),
 'entries',coalesce((select jsonb_agg(to_jsonb(e) || jsonb_build_object('debit',debit::text,'credit',credit::text) order by journal_id,line_no) from public.finance_entries e where owner_id=p_owner),'[]'::jsonb),
 'events',coalesce((select jsonb_agg(to_jsonb(e) order by message_id) from public.finance_email_events e where owner_id=p_owner),'[]'::jsonb),
 'corrections',coalesce((select jsonb_agg(jsonb_build_object('original',original_id,'reversal',reversal_id,'replacement',replacement_id) order by original_id) from public.finance_corrections where owner_id=p_owner),'[]'::jsonb),
 'references',coalesce((select jsonb_agg(to_jsonb(r) order by bank,operation_kind,reference) from public.finance_bank_references r where owner_id=p_owner),'[]'::jsonb))
$$;
create or replace function public.finance_billing_cycles(p_owner uuid) returns jsonb language sql stable security definer set search_path='' as $$
 with latest as (
  select distinct on(account_id) * from public.finance_card_statements where owner_id=p_owner order by account_id,cutoff_date desc
 )
 select coalesce(jsonb_agg(jsonb_build_object('account_id',s.account_id,'cutoff_date',s.cutoff_date,'due_date',s.due_date,'statement_balance',s.statement_balance::text,'interest_free_payment',s.interest_free_payment::text,'paid_observed',p.paid::text,'paid_by_due',p.timely::text,'coverage_complete',f.activated_at<=((s.cutoff_date+1)::timestamp at time zone 'America/Mexico_City')) order by s.account_id),'[]'::jsonb)
 from latest s join public.finance_profiles f using(owner_id)
 cross join lateral (
  select coalesce(sum(e.debit),0) paid,coalesce(sum(e.debit) filter(where (j.occurred_at at time zone 'America/Mexico_City')::date<=s.due_date),0) timely
  from public.finance_entries e join public.finance_journals j using(owner_id,journal_id)
  where e.owner_id=s.owner_id and e.account_id=s.account_id and j.kind='card_payment' and not exists(select 1 from public.finance_corrections x where x.owner_id=j.owner_id and x.original_id=j.journal_id) and j.occurred_at<=now() and (j.occurred_at at time zone 'America/Mexico_City')::date>s.cutoff_date
 ) p
$$;
create function public.finance_reconciliation_history(p_owner uuid) returns jsonb
language sql stable security definer set search_path='' as $$
 select coalesce(jsonb_agg(to_jsonb(a)-'owner_id' order by created_at desc,request_id),'[]'::jsonb) from public.finance_reconciliation_audit a where owner_id=p_owner
$$;
-- All writers take the same profile lock; do not permit historical changes in a closed yield period.
create function public.finance_reconciliation_guard(p_owner uuid,p_at timestamptz,p_debit text,p_credit text) returns void
language plpgsql security definer set search_path='' as $$
begin
 if p_at is null or p_at>now() or p_at<(select activated_at from public.finance_profiles where owner_id=p_owner) then raise exception 'invalid date'; end if;
 if exists(select 1 from public.finance_yield_reconciliations where owner_id=p_owner and account_id in (p_debit,p_credit) and through >= (p_at at time zone 'America/Mexico_City')::date) then raise exception 'period reconciled'; end if;
end $$;
-- Internal balanced posting, only for adjustment/reversal. Never exposed to client roles.
create function public.finance_post_reconciliation_entry(p_owner uuid,p_id text,p_kind text,p_at timestamptz,p_debit text,p_credit text,p_amount numeric,p_description text) returns void
language plpgsql security definer set search_path='' as $$
begin
 if p_kind not in ('adjustment','reversal') or p_debit=p_credit or p_amount is null or not (p_amount>0 and p_amount<=999999999999.99 and p_amount=round(p_amount,2)) then raise exception 'invalid adjustment'; end if;
 perform public.finance_reconciliation_guard(p_owner,p_at,p_debit,p_credit);
 insert into public.finance_journals(owner_id,journal_id,kind,occurred_at,description) values(p_owner,p_id,p_kind,p_at,p_description);
 insert into public.finance_entries(owner_id,journal_id,line_no,account_id,debit,credit) values(p_owner,p_id,1,p_debit,p_amount,0),(p_owner,p_id,2,p_credit,0,p_amount);
end $$;
create function public.finance_reconciliation_write(p_owner uuid,p_expected jsonb,p_request uuid,p_command jsonb) returns jsonb
language plpgsql security definer set search_path='' as $$
declare a text:=p_command->>'action'; why text:=trim(p_command->>'reason'); jid text; rev text; replacement text; old public.finance_journals%rowtype; d public.finance_entries%rowtype; c public.finance_entries%rowtype; ev public.finance_email_events%rowtype; prior public.finance_reconciliation_audit%rowtype; j jsonb; res jsonb; acct text; k text; bal numeric; reported numeric; delta numeric; at_time timestamptz; ref text; op text; mid text; known text; amt numeric;
begin
 perform 1 from public.finance_profiles where owner_id=p_owner for update;
 if not found then raise exception 'unknown profile'; end if;
 select * into prior from public.finance_reconciliation_audit where owner_id=p_owner and request_id=p_request;
 if found then
  if prior.command is distinct from p_command then raise exception 'conflicting request'; end if;
  return prior.result;
 end if;
 if public.finance_snapshot(p_owner) is distinct from p_expected then raise exception 'stale preview' using errcode='40001'; end if;
 if coalesce(length(why),0) not between 1 and 500 or p_request is null then raise exception 'reason required'; end if;
 if a='balance' then
  acct:=p_command->>'account_id'; reported:=(p_command->>'reported_balance')::numeric;
  select kind,balance into k,bal from public.finance_balances where owner_id=p_owner and account_id=acct;
  if not found or reported is null or abs(reported)>999999999999.99 or reported<>round(reported,2) or bal is distinct from (p_command->>'expected_balance')::numeric then raise exception 'invalid or stale balance'; end if;
  delta:=reported-bal; jid:=null;
  if delta<>0 then
   if (p_command->>'adjust')::boolean is distinct from true then raise exception 'explicit adjustment required'; end if;
   jid:='adjustment:'||p_request;
   -- now() is transaction start; use it consistently for validation.
   at_time:=now();
   perform public.finance_post_reconciliation_entry(p_owner,jid,'adjustment',at_time,case when (delta>0)=(k='asset') then acct else '@equity' end,case when (delta>0)=(k='asset') then '@equity' else acct end,abs(delta),'Ajuste de conciliación: '||why);
  end if;
  res:=jsonb_build_object('account_id',acct,'before',bal::text,'reported',reported::text,'difference',delta::text,'journal_id',jid,'as_of',now());
 elsif a in ('correct','cancel') then
  jid:=p_command->>'journal_id';
  select * into old from public.finance_journals where owner_id=p_owner and journal_id=jid;
  if not found or old.kind not in ('expense','income','transfer','card_payment') or exists(select 1 from public.finance_corrections where owner_id=p_owner and original_id=jid) then raise exception 'movement not editable'; end if;
  select * into strict d from public.finance_entries where owner_id=p_owner and journal_id=jid and debit>0;
  select * into strict c from public.finance_entries where owner_id=p_owner and journal_id=jid and credit>0;
  rev:='reversal:'||p_request;
  perform public.finance_post_reconciliation_entry(p_owner,rev,'reversal',old.occurred_at,c.account_id,d.account_id,d.debit,'Reversión: '||why);
  if a='correct' then
   j:=p_command->'journal'; replacement:='correction:'||p_request;
   if j->>'kind' is distinct from old.kind then raise exception 'kind cannot change'; end if;
   perform public.finance_reconciliation_guard(p_owner,(j->>'at')::timestamptz,j->>'debit',j->>'credit');
   if old.kind='card_payment' and not exists(select 1 from public.finance_accounts where owner_id=p_owner and account_id=j->>'debit' and payment_account=j->>'credit' and kind='liability') then raise exception 'wrong payment account'; end if;
   if coalesce(length(trim(j->>'description')),0) not between 1 and 200 then raise exception 'invalid description'; end if;
   perform public.finance_post_journal(p_owner,replacement,old.kind,(j->>'at')::timestamptz,j->>'debit',j->>'credit',(j->>'amount')::numeric,j->>'description');
   insert into public.finance_category_assignments(owner_id,journal_id,category_id) select owner_id,replacement,category_id from public.finance_category_assignments where owner_id=p_owner and journal_id=jid;
  end if;
  insert into public.finance_corrections values(p_owner,jid,rev,replacement);
  res:=jsonb_build_object('original',jid,'reversal',rev,'replacement',replacement,'original_description',old.description,'original_amount',d.debit::text,'original_at',old.occurred_at,'original_debit',d.account_id,'original_credit',c.account_id,'original_kind',old.kind);
 elsif a in ('discard','link','post') then
  mid:=p_command->>'message_id';
  select * into ev from public.finance_email_events where owner_id=p_owner and message_id=mid;
  if not found or ev.status<>'review' then raise exception 'notification not pending'; end if;
  if a='discard' then
   update public.finance_email_events set status='discarded',reason=why where owner_id=p_owner and message_id=mid;
  else
   ref:=nullif(ev.evidence#>>'{transaction,reference}',''); op:=ev.evidence#>>'{transaction,kind}';
   if a='link' then
    jid:=p_command->>'journal_id';
    select * into old from public.finance_journals where owner_id=p_owner and journal_id=jid;
    if not found or old.kind not in ('expense','income','transfer','card_payment') or exists(select 1 from public.finance_corrections where owner_id=p_owner and original_id=jid) then raise exception 'invalid link'; end if;
    select sum(debit) into amt from public.finance_entries where owner_id=p_owner and journal_id=jid;
    if not coalesce(case ev.evidence#>>'{transaction,kind}' when 'card_purchase' then old.kind='expense' when 'credit_card_payment' then old.kind='card_payment' when 'transfer_in' then old.kind in ('income','transfer') when 'transfer_out' then old.kind in ('expense','transfer') else false end,false) or ev.evidence#>>'{transaction,currency}' is distinct from 'MXN' or amt is distinct from (ev.evidence#>>'{transaction,amount}')::numeric then raise exception 'link amount mismatch'; end if;
   else
    j:=p_command->'journal'; jid:='email:'||mid; k:=j->>'kind';
    if k not in ('expense','income','transfer','card_payment') or coalesce(length(trim(j->>'description')),0) not between 1 and 200 then raise exception 'invalid review movement'; end if;
    perform public.finance_reconciliation_guard(p_owner,(j->>'at')::timestamptz,j->>'debit',j->>'credit');
    if k='card_payment' and not exists(select 1 from public.finance_accounts where owner_id=p_owner and account_id=j->>'debit' and payment_account=j->>'credit' and kind='liability') then raise exception 'wrong payment account'; end if;
    perform public.finance_post_journal(p_owner,jid,k,(j->>'at')::timestamptz,j->>'debit',j->>'credit',(j->>'amount')::numeric,j->>'description');
   end if;
   if ref is not null then
    if ev.bank is null or op is null then raise exception 'invalid reference'; end if;
    select journal_id into known from public.finance_bank_references where owner_id=p_owner and bank=ev.bank and operation_kind=op and reference=ref;
    if found and known<>jid then raise exception 'reference already linked'; end if;
    insert into public.finance_bank_references values(p_owner,ev.bank,op,ref,jid) on conflict do nothing;
   end if;
   update public.finance_email_events set status='posted',reason=null,journal_id=jid where owner_id=p_owner and message_id=mid;
  end if;
  res:=jsonb_build_object('message_id',mid,'journal_id',jid);
 else raise exception 'invalid action'; end if;
 insert into public.finance_reconciliation_audit(owner_id,request_id,action,command,result) values(p_owner,p_request,a,p_command,res);
 return res;
end $$;
-- No direct client write privileges, including internal helpers.
revoke all on function public.finance_reconciliation_history(uuid),public.finance_reconciliation_guard(uuid,timestamptz,text,text),public.finance_post_reconciliation_entry(uuid,text,text,timestamptz,text,text,numeric,text),public.finance_reconciliation_write(uuid,jsonb,uuid,jsonb) from public,anon,authenticated,service_role;
grant execute on function public.finance_reconciliation_history(uuid),public.finance_reconciliation_write(uuid,jsonb,uuid,jsonb) to service_role;
create or replace function public.finance_post_email(p_owner uuid,p_id text,p_kind text,p_at timestamptz,p_debit text,p_credit text,p_amount numeric,p_description text,p_message_id text,p_bank text,p_evidence jsonb,p_operation_kind text default null,p_reference text default null) returns text
language plpgsql security definer set search_path='' as $$
declare old public.finance_email_events%rowtype; prior text;
begin
 if coalesce(p_message_id,'')='' or coalesce(p_bank,'')='' or p_evidence is null or jsonb_typeof(p_evidence)<>'object' or ((p_reference is null)<>(p_operation_kind is null)) or p_reference='' or p_operation_kind='' then raise exception 'invalid email evidence'; end if;
 perform 1 from public.finance_profiles where owner_id=p_owner for update;
 if not found then raise exception 'unknown profile'; end if;
 select * into old from public.finance_email_events where owner_id=p_owner and message_id=p_message_id;
 if found and (old.evidence<>p_evidence or old.bank is distinct from p_bank or (old.journal_id is not null and old.journal_id<>p_id) or old.status in ('historical','discarded')) then raise exception 'conflicting email evidence'; end if;
 if exists(select 1 from public.finance_corrections where owner_id=p_owner and original_id=p_id) and (old.journal_id is distinct from p_id or old.status is distinct from 'posted') then raise exception 'superseded journal requires review'; end if;
 if p_reference is not null then
  select journal_id into prior from public.finance_bank_references where owner_id=p_owner and bank=p_bank and operation_kind=p_operation_kind and reference=p_reference;
  if found and prior<>p_id then raise exception 'conflicting bank reference'; end if;
 end if;
 perform public.finance_post_journal(p_owner,p_id,p_kind,p_at,p_debit,p_credit,p_amount,p_description);
 insert into public.finance_email_events(owner_id,message_id,bank,evidence,status,journal_id) values(p_owner,p_message_id,p_bank,p_evidence,'posted',p_id)
 on conflict(owner_id,message_id) do update set status='posted',reason=null,journal_id=excluded.journal_id;
 if p_reference is not null then insert into public.finance_bank_references values(p_owner,p_bank,p_operation_kind,p_reference,p_id) on conflict do nothing; end if;
 return p_id;
end $$;
create or replace function public.finance_apply_batch(p_owner uuid,p_expected jsonb,p_events jsonb) returns void
language plpgsql security definer set search_path='' as $$
declare e jsonb; j jsonb; old public.finance_email_events%rowtype;
begin
 perform 1 from public.finance_profiles where owner_id=p_owner for update;
 if not found then raise exception 'unknown profile'; end if;
 if public.finance_snapshot(p_owner) is distinct from p_expected then raise exception 'stale snapshot; reload and retry'; end if;
 for e in select value from jsonb_array_elements(p_events) loop
  if e->>'status'='posted' then
   j=e->'journal';
   perform public.finance_post_email(p_owner,j->>'id',j->>'kind',(j->>'at')::timestamptz,j->>'debit',j->>'credit',(j->>'amount')::numeric,j->>'description',e->>'message_id',e->>'bank',e->'evidence',e->>'operation_kind',e->>'reference');
  elsif e->>'status' in ('review','historical') then
   select * into old from public.finance_email_events where owner_id=p_owner and message_id=e->>'message_id';
   if found and (old.status='posted' or old.status in ('historical','discarded') or old.evidence is distinct from e->'evidence' or old.bank is distinct from e->>'bank') then raise exception 'conflicting pending evidence'; end if;
   insert into public.finance_email_events(owner_id,message_id,bank,evidence,status,reason) values(p_owner,e->>'message_id',e->>'bank',e->'evidence',e->>'status',e->>'reason') on conflict(owner_id,message_id) do update set status=excluded.status,reason=excluded.reason;
  else raise exception 'invalid event status'; end if;
 end loop;
end $$;
commit;

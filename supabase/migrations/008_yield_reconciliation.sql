begin;
create table public.finance_yield_reconciliations (
 owner_id uuid not null, account_id text not null, through date not null,
 reported_balance numeric(14,2) not null check(reported_balance>=0),
 actual_yield numeric(14,2) not null check(actual_yield>=0),
 created_at timestamptz not null default now(),
 primary key(owner_id,account_id,through),
 foreign key(owner_id,account_id) references public.finance_accounts(owner_id,account_id)
);
alter table public.finance_yield_reconciliations enable row level security;
create policy owner_read on public.finance_yield_reconciliations for select to authenticated using (owner_id=auth.uid());
revoke all on public.finance_yield_reconciliations from public,anon,authenticated,service_role;
grant select on public.finance_yield_reconciliations to authenticated,service_role;
create function public.finance_yield_checkpoints(p_owner uuid) returns jsonb language sql stable security definer set search_path='' as $$
 select coalesce(jsonb_agg(jsonb_build_object('account_id',account_id,'through',through,'reported_balance',reported_balance::text,'actual_yield',actual_yield::text) order by account_id,through),'[]'::jsonb) from public.finance_yield_reconciliations where owner_id=p_owner
$$;
create function public.finance_reconcile_yield(p_owner uuid,p_account text,p_through date,p_reported numeric,p_actual numeric,p_expected jsonb,p_rates jsonb,p_checkpoints jsonb) returns void language plpgsql security definer set search_path='' as $$
declare activation timestamptz; boundary timestamptz; balance numeric; prior public.finance_yield_reconciliations%rowtype;
begin
 select activated_at into activation from public.finance_profiles where owner_id=p_owner for update;
 if not found then raise exception 'unknown profile'; end if;
 if public.finance_snapshot(p_owner) is distinct from p_expected or public.finance_yield_rates_list(p_owner) is distinct from p_rates or public.finance_yield_checkpoints(p_owner) is distinct from p_checkpoints then raise exception 'stale reconciliation' using errcode='40001'; end if;
 if p_through is null or p_through >= (now() at time zone 'America/Mexico_City')::date or p_through < (activation at time zone 'America/Mexico_City')::date then raise exception 'invalid closed day'; end if;
 if p_reported is null or p_actual is null or p_reported<0 or p_actual<0 or p_reported>999999999999.99 or p_actual>999999999999.99 or p_reported<>round(p_reported,2) or p_actual<>round(p_actual,2) then raise exception 'invalid amount'; end if;
 if not exists(select 1 from public.finance_accounts where owner_id=p_owner and account_id=p_account and kind='asset' and institution<>'cash') or not exists(select 1 from public.finance_yield_rates where owner_id=p_owner and account_id=p_account) then raise exception 'invalid account'; end if;
 select * into prior from public.finance_yield_reconciliations where owner_id=p_owner and account_id=p_account order by through desc limit 1;
 if found then
  if p_through<=prior.through then raise exception 'period already reconciled'; end if;
  select coalesce(sum(e.debit-e.credit),0) into balance from public.finance_entries e join public.finance_journals j using(owner_id,journal_id) where e.owner_id=p_owner and e.account_id=p_account and j.occurred_at < ((prior.through+1)::timestamp at time zone 'America/Mexico_City');
  if balance<>prior.reported_balance then raise exception 'prior balance changed'; end if;
 end if;
 boundary:=((p_through+1)::timestamp at time zone 'America/Mexico_City');
 select coalesce(sum(e.debit-e.credit),0) into balance from public.finance_entries e join public.finance_journals j using(owner_id,journal_id) where e.owner_id=p_owner and e.account_id=p_account and j.occurred_at<boundary;
 if p_reported-balance<>p_actual then raise exception 'difference is not confirmed yield'; end if;
 if p_actual>0 then perform public.finance_post_journal(p_owner,'yield-reconciliation:'||p_account||':'||p_through::text,'yield',boundary-interval '1 microsecond',p_account,'@income',p_actual,'Confirmed yield reconciliation'); end if;
 insert into public.finance_yield_reconciliations(owner_id,account_id,through,reported_balance,actual_yield) values(p_owner,p_account,p_through,p_reported,p_actual);
end $$;
revoke all on function public.finance_yield_checkpoints(uuid),public.finance_reconcile_yield(uuid,text,date,numeric,numeric,jsonb,jsonb,jsonb) from public,anon,authenticated,service_role;
grant execute on function public.finance_yield_checkpoints(uuid),public.finance_reconcile_yield(uuid,text,date,numeric,numeric,jsonb,jsonb,jsonb) to service_role;
commit;

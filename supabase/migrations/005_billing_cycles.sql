begin;
create table public.finance_card_statements (
 owner_id uuid not null,
 account_id text not null,
 cutoff_date date not null,
 due_date date not null check(due_date>=cutoff_date),
 statement_balance numeric not null check(statement_balance between 0 and 999999999999.99 and statement_balance=round(statement_balance,2)),
 interest_free_payment numeric not null check(interest_free_payment>=0 and interest_free_payment<=statement_balance and interest_free_payment=round(interest_free_payment,2)),
 updated_at timestamptz not null default now(),
 primary key(owner_id,account_id,cutoff_date),
 foreign key(owner_id,account_id) references public.finance_accounts(owner_id,account_id)
);
alter table public.finance_card_statements enable row level security;
revoke all on public.finance_card_statements from public,anon,authenticated,service_role;
grant select on public.finance_card_statements to authenticated,service_role;
create policy owner_read on public.finance_card_statements for select to authenticated using(owner_id=(select auth.uid()));
create function public.finance_save_statement(p_owner uuid,p_account text,p_cutoff date,p_due date,p_balance numeric,p_interest_free numeric) returns void language plpgsql security definer set search_path='' as $$
begin
 perform 1 from public.finance_profiles where owner_id=p_owner for update;
 if not found then raise exception 'unknown profile'; end if;
 if not exists(select 1 from public.finance_accounts where owner_id=p_owner and account_id=p_account and kind='liability') then raise exception 'invalid card'; end if;
 if p_cutoff is null or p_cutoff>(now() at time zone 'America/Mexico_City')::date then raise exception 'future or missing cutoff'; end if;
 insert into public.finance_card_statements(owner_id,account_id,cutoff_date,due_date,statement_balance,interest_free_payment)
 values(p_owner,p_account,p_cutoff,p_due,p_balance,p_interest_free)
 on conflict(owner_id,account_id,cutoff_date) do update set due_date=excluded.due_date,statement_balance=excluded.statement_balance,interest_free_payment=excluded.interest_free_payment,updated_at=now();
end $$;
create function public.finance_billing_cycles(p_owner uuid) returns jsonb language sql stable security definer set search_path='' as $$
 with latest as (
  select distinct on(account_id) * from public.finance_card_statements where owner_id=p_owner order by account_id,cutoff_date desc
 )
 select coalesce(jsonb_agg(jsonb_build_object('account_id',s.account_id,'cutoff_date',s.cutoff_date,'due_date',s.due_date,'statement_balance',s.statement_balance::text,'interest_free_payment',s.interest_free_payment::text,'paid_observed',p.paid::text,'paid_by_due',p.timely::text,'coverage_complete',f.activated_at<=((s.cutoff_date+1)::timestamp at time zone 'America/Mexico_City')) order by s.account_id),'[]'::jsonb)
 from latest s join public.finance_profiles f using(owner_id)
 cross join lateral (
  select coalesce(sum(e.debit),0) paid,coalesce(sum(e.debit) filter(where (j.occurred_at at time zone 'America/Mexico_City')::date<=s.due_date),0) timely
  from public.finance_entries e join public.finance_journals j using(owner_id,journal_id)
  where e.owner_id=s.owner_id and e.account_id=s.account_id and j.kind='card_payment' and j.occurred_at<=now() and (j.occurred_at at time zone 'America/Mexico_City')::date>s.cutoff_date
 ) p
$$;
revoke all on function public.finance_save_statement(uuid,text,date,date,numeric,numeric) from public,anon,authenticated,service_role;
revoke all on function public.finance_billing_cycles(uuid) from public,anon,authenticated,service_role;
grant execute on function public.finance_save_statement(uuid,text,date,date,numeric,numeric) to service_role;
grant execute on function public.finance_billing_cycles(uuid) to service_role;
commit;

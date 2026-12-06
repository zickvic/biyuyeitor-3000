begin;
alter table public.finance_card_statements add column initial_pending numeric check(initial_pending>=0 and initial_pending<=interest_free_payment and initial_pending=round(initial_pending,2));
create function public.finance_save_initial_pending(p_owner uuid,p_account text,p_cutoff date,p_pending numeric) returns void language plpgsql security definer set search_path='' as $$
declare anchor timestamptz;
begin
 select greatest(f.activated_at,a.opened_at) into anchor from public.finance_profiles f join public.finance_accounts a using(owner_id) where f.owner_id=p_owner and a.account_id=p_account and a.kind='liability' and a.archived_at is null for update of f;
 if not found or anchor<=((p_cutoff+1)::timestamp at time zone 'America/Mexico_City') or p_pending is null or p_pending<0 or p_pending<>round(p_pending,2) then raise exception 'invalid initial obligation'; end if;
 update public.finance_card_statements set initial_pending=p_pending,updated_at=now() where owner_id=p_owner and account_id=p_account and cutoff_date=p_cutoff and p_pending<=interest_free_payment and cutoff_date=(select max(cutoff_date) from public.finance_card_statements where owner_id=p_owner and account_id=p_account);
 if not found then raise exception 'invalid statement or amount'; end if;
end $$;
-- A corrected statement invalidates the prior confirmation if its relevant facts change.
create function public.finance_reset_initial_pending() returns trigger language plpgsql set search_path='' as $$
begin
 if (new.statement_balance,new.interest_free_payment,new.due_date) is distinct from (old.statement_balance,old.interest_free_payment,old.due_date) then new.initial_pending=null; end if;
 return new;
end $$;
create trigger finance_reset_initial_pending before update on public.finance_card_statements for each row execute function public.finance_reset_initial_pending();
create or replace function public.finance_billing_cycles(p_owner uuid) returns jsonb language sql stable security definer set search_path='' as $$
 with latest as (select distinct on(account_id) * from public.finance_card_statements where owner_id=p_owner order by account_id,cutoff_date desc)
 select coalesce(jsonb_agg(jsonb_build_object('account_id',s.account_id,'cutoff_date',s.cutoff_date,'due_date',s.due_date,'statement_balance',s.statement_balance::text,'interest_free_payment',s.interest_free_payment::text,'initial_pending',s.initial_pending::text,'initial_anchor',greatest(f.activated_at,a.opened_at),'paid_observed',p.paid::text,'paid_by_due',p.timely::text,'coverage_complete',greatest(f.activated_at,a.opened_at)<=((s.cutoff_date+1)::timestamp at time zone 'America/Mexico_City')) order by s.account_id),'[]'::jsonb)
 from latest s join public.finance_profiles f using(owner_id) join public.finance_accounts a using(owner_id,account_id)
 cross join lateral (
 select coalesce(sum(e.debit),0) paid,coalesce(sum(e.debit) filter(where (j.occurred_at at time zone 'America/Mexico_City')::date<=s.due_date),0) timely
 from public.finance_entries e join public.finance_journals j using(owner_id,journal_id)
 where e.owner_id=s.owner_id and e.account_id=s.account_id and j.kind='card_payment' and j.occurred_at<=now() and j.occurred_at>=greatest(f.activated_at,a.opened_at) and (j.occurred_at at time zone 'America/Mexico_City')::date>s.cutoff_date
 and not exists(select 1 from public.finance_corrections c where c.owner_id=j.owner_id and c.original_id=j.journal_id)
 ) p
$$;
revoke all on function public.finance_save_initial_pending(uuid,text,date,numeric),public.finance_reset_initial_pending() from public,anon,authenticated,service_role;
grant execute on function public.finance_save_initial_pending(uuid,text,date,numeric) to service_role;
commit;

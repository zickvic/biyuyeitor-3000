begin;
create function public.finance_post_manual(p_owner uuid,p_id text,p_kind text,p_at timestamptz,p_debit text,p_credit text,p_amount numeric,p_description text) returns text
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
 -- A matching imported movement is not silently counted twice.
 if exists(select 1 from public.finance_journals j join public.finance_entries d using(owner_id,journal_id) join public.finance_entries c using(owner_id,journal_id) where j.owner_id=p_owner and j.journal_id like 'email:%' and j.kind=p_kind and abs(extract(epoch from j.occurred_at-p_at))<=86400 and d.account_id=p_debit and d.debit=p_amount and c.account_id=p_credit and c.credit=p_amount) then raise exception 'possible imported duplicate'; end if;
 return public.finance_post_journal(p_owner,p_id,p_kind,p_at,p_debit,p_credit,p_amount,p_description);
end $$;
revoke all on function public.finance_post_manual(uuid,text,text,timestamptz,text,text,numeric,text) from public,anon,authenticated,service_role;
grant execute on function public.finance_post_manual(uuid,text,text,timestamptz,text,text,numeric,text) to service_role;
commit;

begin;
create function public.finance_gmail_context(p_owner uuid) returns jsonb
language sql stable security definer set search_path='' as $$
 select jsonb_build_object('snapshot',public.finance_snapshot(p_owner),'settings',coalesce((select settings from public.finance_setup_settings where owner_id=p_owner),'{}'::jsonb),'checkpoints',public.finance_yield_checkpoints(p_owner))
$$;
create function public.finance_apply_gmail(p_owner uuid,p_expected jsonb,p_events jsonb) returns void
language plpgsql security definer set search_path='' as $$
declare e jsonb; j jsonb;
begin
 perform 1 from public.finance_profiles where owner_id=p_owner for update;
 if not found then raise exception 'unknown profile'; end if;
 if public.finance_gmail_context(p_owner) is distinct from p_expected then raise exception 'stale import preview' using errcode='40001'; end if;
 for e in select value from jsonb_array_elements(p_events) loop
  if e->>'status'='posted' then
   j=e->'journal';
   if (j->>'at')::timestamptz>now() then raise exception 'future operation'; end if;
   if not exists(select 1 from public.finance_journals where owner_id=p_owner and journal_id=j->>'id') and exists(select 1 from public.finance_yield_reconciliations where owner_id=p_owner and account_id in (j->>'debit',j->>'credit') and through >= ((j->>'at')::timestamptz at time zone 'America/Mexico_City')::date) then raise exception 'period reconciled'; end if;
  end if;
 end loop;
 perform public.finance_apply_batch(p_owner,p_expected->'snapshot',p_events);
end $$;
revoke all on function public.finance_gmail_context(uuid),public.finance_apply_gmail(uuid,jsonb,jsonb) from public,anon,authenticated,service_role;
grant execute on function public.finance_gmail_context(uuid),public.finance_apply_gmail(uuid,jsonb,jsonb) to service_role;
commit;

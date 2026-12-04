begin;
-- Bootstrap an empty profile atomically; never replace an existing profile.
create function public.finance_initialize(p_owner uuid,p_at timestamptz,p_accounts jsonb) returns void
language plpgsql security definer set search_path='' as $$
declare a jsonb; n numeric;
begin
 if p_at is null or jsonb_typeof(p_accounts) is distinct from 'array' or jsonb_array_length(p_accounts)=0 then raise exception 'invalid setup'; end if;
 insert into public.finance_profiles(owner_id,activated_at) values(p_owner,p_at);
 insert into public.finance_accounts(owner_id,account_id,institution,kind) values(p_owner,'@equity','internal','equity'),(p_owner,'@expense','internal','expense'),(p_owner,'@income','internal','income');
 for a in select value from jsonb_array_elements(p_accounts) loop
  if coalesce(a->>'kind','') not in ('asset','liability') or coalesce(a->>'id','')='' or left(a->>'id',1)='@' then raise exception 'invalid account'; end if;
  insert into public.finance_accounts(owner_id,account_id,institution,kind,last4) values(p_owner,a->>'id',a->>'institution',a->>'kind',array(select jsonb_array_elements_text(coalesce(a->'last4','[]'::jsonb))));
 end loop;
 for a in select value from jsonb_array_elements(p_accounts) loop
  if a->>'payment_account' is not null then
   if not exists(select 1 from public.finance_accounts where owner_id=p_owner and account_id=a->>'payment_account' and kind='asset') then raise exception 'invalid payment account'; end if;
   update public.finance_accounts set payment_account=a->>'payment_account' where owner_id=p_owner and account_id=a->>'id';
  end if;
  n=coalesce((a->>'opening')::numeric,0);
  if n<0 or n<>round(n,2) or n>999999999999.99 then raise exception 'invalid opening'; end if;
  if n>0 then perform public.finance_post_journal(p_owner,'@opening:'||(a->>'id'),'opening',p_at,case when a->>'kind'='asset' then a->>'id' else '@equity' end,case when a->>'kind'='asset' then '@equity' else a->>'id' end,n,''); end if;
 end loop;
end $$;
-- Consistent snapshot, including all evidence and references, in one statement.
create function public.finance_snapshot(p_owner uuid) returns jsonb
language sql stable security definer set search_path='' as $$
 select jsonb_build_object('profile',(select to_jsonb(p) from public.finance_profiles p where owner_id=p_owner),
 'accounts',coalesce((select jsonb_agg(to_jsonb(a) order by account_id) from public.finance_accounts a where owner_id=p_owner),'[]'::jsonb),
 'journals',coalesce((select jsonb_agg(to_jsonb(j) order by journal_id) from public.finance_journals j where owner_id=p_owner),'[]'::jsonb),
 'entries',coalesce((select jsonb_agg(to_jsonb(e) || jsonb_build_object('debit',debit::text,'credit',credit::text) order by journal_id,line_no) from public.finance_entries e where owner_id=p_owner),'[]'::jsonb),
 'events',coalesce((select jsonb_agg(to_jsonb(e) order by message_id) from public.finance_email_events e where owner_id=p_owner),'[]'::jsonb),
 'references',coalesce((select jsonb_agg(to_jsonb(r) order by bank,operation_kind,reference) from public.finance_bank_references r where owner_id=p_owner),'[]'::jsonb))
$$;
-- Compare the entire prior snapshot under the same lock used by migration 001.
create function public.finance_apply_batch(p_owner uuid,p_expected jsonb,p_events jsonb) returns void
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
   if found and (old.status='posted' or old.status='historical' or old.evidence is distinct from e->'evidence' or old.bank is distinct from e->>'bank') then raise exception 'conflicting pending evidence'; end if;
   insert into public.finance_email_events(owner_id,message_id,bank,evidence,status,reason) values(p_owner,e->>'message_id',e->>'bank',e->'evidence',e->>'status',e->>'reason') on conflict(owner_id,message_id) do update set status=excluded.status,reason=excluded.reason;
  else raise exception 'invalid event status'; end if;
 end loop;
end $$;
revoke all on function public.finance_initialize(uuid,timestamptz,jsonb), public.finance_snapshot(uuid), public.finance_apply_batch(uuid,jsonb,jsonb) from public,anon,authenticated,service_role;
grant execute on function public.finance_initialize(uuid,timestamptz,jsonb), public.finance_snapshot(uuid), public.finance_apply_batch(uuid,jsonb,jsonb) to service_role;
commit;

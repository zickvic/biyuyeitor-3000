begin;
create table public.finance_yield_rates (
 owner_id uuid not null,
 account_id text not null,
 effective date not null,
 basis integer not null check(basis in (360,365,366)),
 tiers jsonb not null,
 primary key(owner_id,account_id,effective),
 foreign key(owner_id,account_id) references public.finance_accounts(owner_id,account_id)
);
alter table public.finance_yield_rates enable row level security;
revoke all on public.finance_yield_rates from public,anon,authenticated,service_role;
grant select on public.finance_yield_rates to authenticated,service_role;
create policy owner_read on public.finance_yield_rates for select to authenticated using(owner_id=(select auth.uid()));
create function public.finance_save_yield_rate(p_owner uuid,p_account text,p_effective date,p_basis integer,p_tiers jsonb) returns void language plpgsql security definer set search_path='' as $$
declare t jsonb; cap numeric; previous numeric:=0; rate numeric;
begin
 perform 1 from public.finance_profiles where owner_id=p_owner for update;
 if not found then raise exception 'unknown profile'; end if;
 if not exists(select 1 from public.finance_accounts where owner_id=p_owner and account_id=p_account and kind='asset' and institution<>'cash') then raise exception 'invalid account'; end if;
 if p_effective is null or p_basis is null or p_basis not in (360,365,366) or p_tiers is null or jsonb_typeof(p_tiers)<>'array' then raise exception 'invalid schedule'; end if;
 if jsonb_array_length(p_tiers) not between 1 and 20 then raise exception 'invalid tier count'; end if;
 for t in select value from jsonb_array_elements(p_tiers) loop
  if jsonb_typeof(t)<>'object' or not (t ? 'cap' and t ? 'annual_percent') or previous is null then raise exception 'invalid tier'; end if;
  if jsonb_typeof(t->'annual_percent')<>'string' or (t->>'annual_percent') !~ '^[0-9]+(\.[0-9]+)?$' then raise exception 'invalid rate'; end if;
  rate:=(t->>'annual_percent')::numeric;
  if rate<0 or rate>100 then raise exception 'invalid rate'; end if;
  if t->'cap'='null'::jsonb then cap:=null;
  else
   if jsonb_typeof(t->'cap')<>'string' or (t->>'cap') !~ '^[0-9]+(\.[0-9]+)?$' then raise exception 'invalid cap'; end if;
   cap:=(t->>'cap')::numeric;
   if cap<=previous or cap>999999999999.99 or cap<>round(cap,2) then raise exception 'invalid cap'; end if;
  end if;
  previous:=cap;
 end loop;
 insert into public.finance_yield_rates values(p_owner,p_account,p_effective,p_basis,p_tiers);
end $$;
create function public.finance_yield_rates_list(p_owner uuid) returns jsonb language sql stable security definer set search_path='' as $$
 select coalesce(jsonb_agg(jsonb_build_object('account_id',account_id,'effective',effective,'basis',basis,'tiers',tiers) order by account_id,effective),'[]'::jsonb) from public.finance_yield_rates where owner_id=p_owner
$$;
revoke all on function public.finance_save_yield_rate(uuid,text,date,integer,jsonb) from public,anon,authenticated,service_role;
revoke all on function public.finance_yield_rates_list(uuid) from public,anon,authenticated,service_role;
grant execute on function public.finance_save_yield_rate(uuid,text,date,integer,jsonb) to service_role;
grant execute on function public.finance_yield_rates_list(uuid) to service_role;
commit;

begin;
create table public.finance_setup_settings (
 owner_id uuid primary key references public.finance_profiles(owner_id),
 settings jsonb not null check (jsonb_typeof(settings)='object')
);
alter table public.finance_setup_settings enable row level security;
revoke all on public.finance_setup_settings from public,anon,authenticated,service_role;
grant select on public.finance_setup_settings to authenticated,service_role;
create policy owner_read on public.finance_setup_settings for select to authenticated using (owner_id=(select auth.uid()));
create function public.finance_initialize_setup(p_owner uuid,p_at timestamptz,p_accounts jsonb,p_settings jsonb) returns void
language plpgsql security definer set search_path='' as $$
begin
 if p_at is null or p_at>now() or jsonb_typeof(p_settings) is distinct from 'object' or jsonb_typeof(p_settings->'account_names') is distinct from 'object' or jsonb_typeof(p_settings->'own_names') is distinct from 'array' or jsonb_typeof(p_settings->'income_rules') is distinct from 'array' then raise exception 'invalid setup settings'; end if;
 perform public.finance_initialize(p_owner,p_at,p_accounts);
 insert into public.finance_setup_settings values(p_owner,p_settings);
end $$;
revoke all on function public.finance_initialize_setup(uuid,timestamptz,jsonb,jsonb) from public,anon,authenticated,service_role;
grant execute on function public.finance_initialize_setup(uuid,timestamptz,jsonb,jsonb) to service_role;
commit;

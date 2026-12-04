begin;
insert into auth.users(id,email) values ('b0000000-0000-4000-8000-000000000004','finance-smoke-4@example.invalid');
set local role service_role;
do $$
declare o uuid:='b0000000-0000-4000-8000-000000000004'; a jsonb:='[{"id":"cash","institution":"cash","kind":"asset","opening":"1000"}]'; s jsonb:='{"account_names":{"cash":"Cash"},"own_names":[],"income_rules":[]}';
begin
 perform public.finance_initialize_setup(o,now(),a,s);
 if (select balance from public.finance_balances where owner_id=o and account_id='cash') is distinct from 1000::numeric then raise exception 'opening failed'; end if;
 if (select settings from public.finance_setup_settings where owner_id=o) is distinct from s then raise exception 'settings failed'; end if;
 begin
  perform public.finance_initialize_setup(o,now(),a,s);
  raise exception 'unexpected success';
 exception when unique_violation then null; end;
end $$;
reset role;
set local role authenticated;
do $$ begin
 if has_function_privilege(current_user,'public.finance_initialize_setup(uuid,timestamptz,jsonb,jsonb)','EXECUTE') or has_table_privilege(current_user,'public.finance_setup_settings','INSERT') then raise exception 'unexpected client privilege'; end if;
end $$;
reset role;
select 'INITIAL SETUP SMOKE OK (rollback)' as result;
rollback;

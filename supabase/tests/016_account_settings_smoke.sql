begin;
do $$
declare u uuid:=gen_random_uuid(); v uuid:=gen_random_uuid(); t timestamptz:=now()-interval '2 days'; later timestamptz:=now()-interval '1 day'; snap jsonb; a jsonb;
begin
 insert into auth.users(id,email) values(u,u::text||'@example.invalid'),(v,v::text||'@example.invalid');
 perform public.finance_initialize_setup(u,t,'[{"id":"bank","institution":"santander","kind":"asset","opening":"1000","last4":["1111"]}]','{"account_names":{"bank":"Bank"},"own_names":[],"income_rules":[]}');
 perform public.finance_initialize_setup(v,t,'[{"id":"bank","institution":"santander","kind":"asset","opening":"1000","last4":["1111"]}]','{"account_names":{"bank":"Bank"},"own_names":[],"income_rules":[]}');
 snap:=public.finance_snapshot(u);
 a:='{"id":"cash","name":"Cash","institution":"cash","kind":"asset","last4":[],"opening":"1500","payment_account":null}';
 perform public.finance_settings_account(u,a,true,later,snap);
 if (select balance from public.finance_balances where owner_id=u and account_id='cash') is distinct from 1500::numeric then raise exception 'wrong cash balance'; end if;
 if (select activated_at from public.finance_profiles where owner_id=u)<>t or exists(select 1 from public.finance_accounts where owner_id=v and account_id='cash') then raise exception 'profile isolation failed';end if;
 if (select occurred_at from public.finance_journals where owner_id=u and journal_id='@opening:cash')<>later then raise exception 'opening date changed';end if;
 if exists(select 1 from public.finance_entries where owner_id=u and journal_id='@opening:cash' and account_id in ('@income','@expense')) then raise exception 'opening not equity';end if;
 begin perform public.finance_settings_account(u,a,true,later,snap);raise exception 'stale accepted' using errcode='XX000';exception when serialization_failure then null;end;
 snap:=public.finance_snapshot(u);
 perform public.finance_settings_account(u,'{"id":"bank","name":"Renamed","institution":"santander","kind":"asset","last4":[],"opening":"0","payment_account":null}',false,null,snap);
 if (select balance from public.finance_balances where owner_id=u and account_id='bank')<>1000 or (select cardinality(last4) from public.finance_accounts where owner_id=u and account_id='bank')<>0 then raise exception 'edit altered balance or alias';end if;
 perform public.finance_settings_identification(u,'{"own_names":["Name"],"income_rules":[{"bank":"santander","origin":"mexpago","concept":"Employer","enabled":false}]}');
 if public.finance_settings_view(u)->'own_names' is distinct from '["Name"]'::jsonb or public.finance_settings_view(v)->'own_names' is distinct from '[]'::jsonb then raise exception 'settings isolation failed';end if;
 if public.finance_settings_view(u)->'accounts' is null or not exists(select 1 from jsonb_array_elements(public.finance_settings_view(u)->'accounts') x where x->>'id'='bank' and x->>'name'='Renamed') then raise exception 'name lost';end if;
 begin perform public.finance_post_journal(u,'old','expense',t,'@expense','cash',1,'before opening');raise exception 'historical posting accepted' using errcode='XX000';exception when raise_exception then null;end;

 begin perform public.finance_settings_archive(u,'cash',true,public.finance_snapshot(u));raise exception 'nonzero archive accepted' using errcode='XX000';exception when raise_exception then null;end;
 perform public.finance_settings_account(u,'{"id":"empty","name":"Empty","institution":"cash","kind":"asset","last4":[],"opening":"0","payment_account":null}',true,later,public.finance_snapshot(u));
 perform public.finance_settings_archive(u,'empty',true,public.finance_snapshot(u));
 if (select archived_at from public.finance_accounts where owner_id=u and account_id='empty') is null then raise exception 'archive failed';end if;
 begin perform public.finance_post_journal(u,'archived','expense',now(),'@expense','empty',1,'archived');raise exception 'archived posting accepted' using errcode='XX000';exception when raise_exception then null;end;
 perform public.finance_settings_archive(u,'empty',false,public.finance_snapshot(u));
 if (select archived_at from public.finance_accounts where owner_id=u and account_id='empty') is not null then raise exception 'reactivation failed';end if;
 if exists(select 1 from public.finance_entries where owner_id=u group by journal_id having sum(debit)<>sum(credit) or count(*)<>2) then raise exception 'unbalanced journal';end if;
 if has_function_privilege('authenticated','public.finance_settings_account(uuid,jsonb,boolean,timestamptz,jsonb)','EXECUTE') then raise exception 'unsafe grant';end if;
end $$;
select 'ACCOUNT SETTINGS SMOKE OK (rollback)' as result;
rollback;

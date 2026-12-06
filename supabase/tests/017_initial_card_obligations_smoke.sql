begin;
do $$
declare u uuid:=gen_random_uuid(); v uuid:=gen_random_uuid(); t timestamptz:=now()-interval '2 days'; c date:=(now() at time zone 'America/Mexico_City')::date-5; r jsonb; before_snapshot jsonb;
begin
 insert into auth.users(id,email) values(u,u::text||'@example.invalid'),(v,v::text||'@example.invalid');
 perform public.finance_initialize_setup(u,t,'[{"id":"bank","institution":"santander","kind":"asset","opening":"10000","last4":["1111"]},{"id":"card","institution":"santander","kind":"liability","opening":"5000","last4":["2222"],"payment_account":"bank"}]','{"account_names":{},"own_names":[],"income_rules":[]}');
 perform public.finance_save_statement(u,'card',c,c+15,5000,4000);
 before_snapshot:=public.finance_snapshot(u);
 perform public.finance_save_initial_pending(u,'card',c,3000);
 if public.finance_snapshot(u) is distinct from before_snapshot then raise exception 'confirmation changed financial snapshot'; end if;
 r:=public.finance_billing_cycles(u)->0;
 if (r->>'initial_pending')::numeric is distinct from 3000::numeric or (r->>'coverage_complete')::boolean is distinct from false then raise exception 'baseline not returned'; end if;
 perform public.finance_post_journal(u,'payment','card_payment',t+interval '1 hour','card','bank',500,'test');
 r:=public.finance_billing_cycles(u)->0;
 if (r->>'paid_observed')::numeric is distinct from 500::numeric then raise exception 'payment not observed'; end if;
 begin perform public.finance_save_initial_pending(u,'card',c,4001);raise exception 'invalid baseline accepted' using errcode='XX000';exception when raise_exception then null;end;
 begin perform public.finance_save_initial_pending(v,'card',c,3000);raise exception 'other owner accepted' using errcode='XX000';exception when raise_exception then null;end;
 perform public.finance_save_statement(u,'card',c,c+15,5000,4000);
 if (public.finance_billing_cycles(u)->0->>'initial_pending')::numeric is distinct from 3000::numeric then raise exception 'identical statement lost baseline'; end if;
 perform public.finance_save_statement(u,'card',c,c+15,5000,3500);
 if public.finance_billing_cycles(u)->0->>'initial_pending' is not null then raise exception 'corrected statement retained stale baseline'; end if;
 if has_function_privilege('authenticated','public.finance_save_initial_pending(uuid,text,date,numeric)','EXECUTE') then raise exception 'unsafe grant'; end if;
end $$;
select 'INITIAL CARD OBLIGATIONS SMOKE OK (rollback)' as result;
rollback;

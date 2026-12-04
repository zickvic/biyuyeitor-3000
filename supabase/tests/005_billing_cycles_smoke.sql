begin;
do $$
declare u uuid:=gen_random_uuid(); v uuid:=gen_random_uuid(); c date:=(now() at time zone 'America/Mexico_City')::date-3; r jsonb; before_balance numeric;
begin
 insert into auth.users(id,email) values(u,u::text||'@example.invalid'),(v,v::text||'@example.invalid');
 perform public.finance_initialize(u,now()-interval '10 days','[{"id":"debit","institution":"santander","kind":"asset","opening":"30000.00"},{"id":"first_card","institution":"santander","kind":"liability","last4":["1234"],"payment_account":"debit","opening":"5000.00"}]'::jsonb);
 perform public.finance_save_card(u,'second_card','Second card',20000,null,null,'debit',array['9999'],true);
 perform public.finance_post_journal(u,'payment1','card_payment',((c+1)::timestamp at time zone 'America/Mexico_City'),'first_card','debit',500,'test');
 perform public.finance_post_journal(u,'purchase2','expense',((c+1)::timestamp at time zone 'America/Mexico_City'),'@expense','second_card',1000,'test');
 perform public.finance_post_journal(u,'payment2','card_payment',((c+2)::timestamp at time zone 'America/Mexico_City'),'second_card','debit',100,'test');
 select balance into before_balance from public.finance_balances where owner_id=u and account_id='first_card';
 perform public.finance_save_statement(u,'first_card',c,c+2,5000,4000);
 perform public.finance_save_statement(u,'second_card',c,c+2,1000,1000);
 r:=public.finance_billing_cycles(u);
 if jsonb_array_length(r)<>2 or not exists(select 1 from jsonb_array_elements(r) x where x->>'account_id'='first_card' and (x->>'paid_observed')::numeric=500 and (x->>'paid_by_due')::numeric=500) or not exists(select 1 from jsonb_array_elements(r) x where x->>'account_id'='second_card' and (x->>'paid_observed')::numeric=100) then raise exception 'incorrect independent payments'; end if;
 if (select balance from public.finance_balances where owner_id=u and account_id='first_card')<>before_balance then raise exception 'statement changed ledger'; end if;
 begin
  perform public.finance_save_statement(u,'debit',c,c+2,5000,4000);
  raise exception 'asset accepted' using errcode='XX000';
 exception when raise_exception then null; end;
 if public.finance_billing_cycles(v)<>'[]'::jsonb then raise exception 'owner isolation failed'; end if;
 if has_function_privilege('authenticated','public.finance_save_statement(uuid,text,date,date,numeric,numeric)','EXECUTE') or has_function_privilege('authenticated','public.finance_billing_cycles(uuid)','EXECUTE') then raise exception 'unexpected RPC access'; end if;
end $$;
select 'BILLING CYCLES SMOKE OK (rollback)' as result;
rollback;

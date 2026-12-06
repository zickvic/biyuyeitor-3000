begin;
do $$
declare u uuid:=gen_random_uuid(); v uuid:=gen_random_uuid(); d date:=(now() at time zone 'America/Mexico_City')::date-2; t timestamptz; snap jsonb; hist jsonb; a jsonb; r jsonb; result_row jsonb; k text; j text; initial_balance numeric;
begin
 t:=d::timestamp at time zone 'America/Mexico_City';
 insert into auth.users(id,email) values(u,u::text||'@example.invalid'),(v,v::text||'@example.invalid');
 perform public.finance_initialize(u,t-interval '10 days','[{"id":"a","institution":"nu","kind":"asset","opening":"1000"},{"id":"c","institution":"nu","kind":"liability","payment_account":"a","opening":"0"}]');
 perform public.finance_initialize(v,t-interval '10 days','[{"id":"a","institution":"nu","kind":"asset","opening":"1000"},{"id":"c","institution":"nu","kind":"liability","payment_account":"a","opening":"0"}]');
 perform public.finance_post_journal(u,'manual:ride','expense',t+interval '12 hours','@expense','c',80,'Uber provisional');
 perform public.finance_post_journal(u,'email:old','expense',t+interval '13 hours','@expense','c',20,'shop');
 snap:=public.finance_snapshot(u);hist:=public.finance_statement_history(u);
 -- Two identical amounts in distinct reviewed rows may represent real separate purchases.
 r:=jsonb_build_object('date',d,'posted_date',d,'kind','expense','description','shop A','amount','25.00');
 a:=jsonb_build_array(jsonb_build_object('row_key',repeat('a',64),'action','import','journal_id','statement:'||repeat('a',64),'at',t,'row',r),jsonb_build_object('row_key',repeat('b',64),'action','import','journal_id','statement:'||repeat('b',64),'at',t,'row',r||'{"description":"shop B"}'::jsonb),jsonb_build_object('row_key',repeat('c',64),'action','link','journal_id','email:old','at',t,'row',r||'{"amount":"20.00","description":"shop"}'::jsonb),jsonb_build_object('row_key',repeat('d',64),'action','correct','journal_id','manual:ride','at',t,'correction_id',gen_random_uuid(),'row',r||'{"amount":"86.50","description":"Uber final"}'::jsonb));
 result_row:=public.finance_statement_confirm(u,snap,hist,'c',a);
 if result_row is distinct from '{"imported":2,"linked":1,"corrected":1}'::jsonb then raise exception 'wrong action counts';end if;
 if (select balance from public.finance_balances where owner_id=u and account_id='c')<>156.50 then raise exception 'incorrect debt after reconciliation';end if;
 if jsonb_array_length(public.finance_statement_history(u))<>4 or jsonb_array_length(public.finance_statement_history(v))<>0 then raise exception 'history isolation failed';end if;
 if jsonb_array_length(public.finance_gmail_context(u)->'statement_history')<>4 then raise exception 'missing Gmail document guard context';end if;
 -- Original preview cannot be applied twice.
 begin perform public.finance_statement_confirm(u,snap,hist,'c',a);raise exception 'stale preview accepted' using errcode='XX000';exception when serialization_failure then null;end;
 -- Existing row cannot be linked to another purchase; entire batch must roll back.
 snap:=public.finance_snapshot(u);hist:=public.finance_statement_history(u);
 a:=jsonb_build_array(jsonb_build_object('row_key',repeat('e',64),'action','import','journal_id','statement:'||repeat('e',64),'at',t,'row',r||'{"amount":"40.00"}'::jsonb),jsonb_build_object('row_key',repeat('f',64),'action','link','journal_id','email:old','at',t,'row',r||'{"amount":"20.00"}'::jsonb));
 begin perform public.finance_statement_confirm(u,snap,hist,'c',a);raise exception 'duplicate link accepted' using errcode='XX000';exception when raise_exception then null;end;
 if public.finance_snapshot(u) is distinct from snap or public.finance_statement_history(u) is distinct from hist then raise exception 'partial batch committed';end if;
 -- A subsequent manual duplicate is blocked under the profile lock.
 begin perform public.finance_post_manual(u,'manual:'||gen_random_uuid(),'expense',t,'@expense','c',25,'duplicate');raise exception 'manual duplicate accepted' using errcode='XX000';exception when raise_exception then null;end;
 if has_function_privilege('authenticated','public.finance_statement_confirm(uuid,jsonb,jsonb,text,jsonb)','EXECUTE') or has_table_privilege('authenticated','public.finance_statement_links','INSERT') then raise exception 'unsafe grants';end if;
 if exists(select 1 from public.finance_entries where owner_id=u group by journal_id having sum(debit)<>sum(credit) or count(*)<>2) then raise exception 'unbalanced journal';end if;
end $$;
select 'DOCUMENT RECONCILIATION SMOKE OK (rollback)' as result;
rollback;

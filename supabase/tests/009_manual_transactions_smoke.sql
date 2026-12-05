begin;
do $$
declare u uuid:=gen_random_uuid(); t timestamptz:=now()-interval '1 day'; j text:='manual:'||gen_random_uuid()::text;
begin
 insert into auth.users(id,email) values(u,u::text||'@example.invalid');
 perform public.finance_initialize(u,t-interval '1 day','[{"id":"a","institution":"santander","kind":"asset","opening":"1000"},{"id":"b","institution":"nu","kind":"asset"},{"id":"c","institution":"santander","kind":"liability","payment_account":"a"}]');
 perform public.finance_post_manual(u,j,'expense',t,'@expense','c',100,'Compra');
 perform public.finance_post_manual(u,j,'expense',t,'@expense','c',100,'Compra');
 perform public.finance_post_manual(u,'manual:'||gen_random_uuid()::text,'card_payment',t,'c','a',40,'Pago');
 if (select balance from public.finance_balances where owner_id=u and account_id='a')<>960 or (select balance from public.finance_balances where owner_id=u and account_id='c')<>60 then raise exception 'wrong balances'; end if;
 if (select count(*) from public.finance_journals where owner_id=u and journal_id=j)<>1 then raise exception 'duplicate journal'; end if;
 begin
  perform public.finance_post_manual(u,'manual:'||gen_random_uuid()::text,'card_payment',t,'c','b',1,'Wrong');
  raise exception 'wrong payment accepted' using errcode='XX000';
 exception when raise_exception then null; end;
 if has_function_privilege('authenticated','public.finance_post_manual(uuid,text,text,timestamptz,text,text,numeric,text)','EXECUTE') then raise exception 'unexpected privilege'; end if;
end $$;
select 'MANUAL TRANSACTIONS SMOKE OK (rollback)' as result;
rollback;

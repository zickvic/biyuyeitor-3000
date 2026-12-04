begin;
do $$
declare u uuid:=gen_random_uuid(); v uuid:=gen_random_uuid(); cards jsonb;
begin
 insert into auth.users(id,email) values(u,u::text||'@example.invalid'),(v,v::text||'@example.invalid');
 perform public.finance_initialize(u,now()-interval '1 day','[{"id":"debit","institution":"santander","kind":"asset","opening":"30000.00"},{"id":"first_card","institution":"santander","kind":"liability","last4":["1234"],"payment_account":"debit","opening":"5000.00"}]'::jsonb);
 perform public.finance_save_card(u,'second_card','Second card',20000,'2026-12-15','2027-01-05','debit',array['9999'],true);
 cards:=public.finance_cards(u);
 if jsonb_array_length(cards)<>2 or not exists(select 1 from jsonb_array_elements(cards) c where c->>'id'='second_card' and (c->>'debt')::numeric=0) then raise exception 'new card failed'; end if;
 if (select count(*) from public.finance_journals where owner_id=u)<>2 then raise exception 'unexpected journal'; end if;
 perform public.finance_save_card(u,'first_card','First card',30000,null,null,'debit',array['1234'],false);
 if (select balance from public.finance_balances where owner_id=u and account_id='first_card')<>5000 then raise exception 'debt changed'; end if;
 begin
  perform public.finance_save_card(u,'third_card','Duplicate',10000,null,null,'debit',array['9999'],true);
  raise exception 'duplicate accepted' using errcode='XX000';
 exception when raise_exception then null; end;
 if public.finance_cards(v)<>'[]'::jsonb then raise exception 'owner isolation failed'; end if;
 if has_function_privilege('authenticated','public.finance_save_card(uuid,text,text,numeric,date,date,text,text[],boolean)','EXECUTE') then raise exception 'unexpected write access'; end if;
end $$;
select 'CREDIT CARDS SMOKE OK (rollback)' as result;
rollback;

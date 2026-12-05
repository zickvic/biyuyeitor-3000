begin;
do $$
declare u uuid:=gen_random_uuid(); v uuid:=gen_random_uuid(); t timestamptz:=now()-interval '1 day'; j text:='manual:'||gen_random_uuid()::text; c bigint; d bigint; r bigint;
begin
 insert into auth.users(id,email) values(u,u::text||'@example.invalid'),(v,v::text||'@example.invalid');
 perform public.finance_initialize(u,t-interval '1 day','[{"id":"a","institution":"santander","kind":"asset","opening":"1000"}]');
 perform public.finance_initialize(v,t-interval '1 day','[{"id":"a","institution":"santander","kind":"asset","opening":"1000"}]');
 perform public.finance_post_manual(u,j,'expense',t,'@expense','a',100,'Cafe');
 c:=public.finance_create_category(u,'Comida','expense','#123456','food');
 d:=public.finance_create_category(v,'Otro','expense','#123456','tag');
 r:=public.finance_create_category_rule(u,c,'cafe',10);
 perform public.finance_assign_category(u,j,c,false);
 if (select category_id from public.finance_category_assignments where owner_id=u and journal_id=j)<>c then raise exception 'assignment missing'; end if;
 begin
  perform public.finance_assign_category(u,j,d,false); raise exception 'cross owner accepted' using errcode='XX000';
 exception when raise_exception then null; end;
 perform public.finance_assign_category(u,j,null,false);
 if not exists(select 1 from public.finance_category_assignments where owner_id=u and journal_id=j and category_id is null) then raise exception 'explicit none missing'; end if;
 perform public.finance_assign_category(u,j,null,true);
 if exists(select 1 from public.finance_category_assignments where owner_id=u and journal_id=j) then raise exception 'auto reset failed'; end if;
 perform public.finance_remove_category_rule(u,r);
 if (select balance from public.finance_balances where owner_id=u and account_id='a')<>900 then raise exception 'balance changed'; end if;
 if jsonb_array_length(public.finance_category_metadata(v)->'categories')<>1 or jsonb_array_length(public.finance_category_metadata(v)->'rules')<>0 then raise exception 'isolation failure'; end if;
 if has_function_privilege('authenticated','public.finance_assign_category(uuid,text,bigint,boolean)','EXECUTE') then raise exception 'unexpected privilege'; end if;
end $$;
select 'CATEGORIES SMOKE OK (rollback)' as result;
rollback;

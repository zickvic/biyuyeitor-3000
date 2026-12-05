begin;
do $$
declare u uuid:=gen_random_uuid(); t timestamptz:=now()-interval '1 day'; ctx jsonb; ev jsonb;
begin
 insert into auth.users(id,email) values(u,u::text||'@example.invalid');
 perform public.finance_initialize(u,t-interval '1 day','[{"id":"a","institution":"santander","kind":"asset","opening":"1000"},{"id":"c","institution":"santander","kind":"liability","payment_account":"a"}]');
 ctx:=public.finance_gmail_context(u);
 ev:=jsonb_build_array(jsonb_build_object('message_id','smoke','bank','santander','status','posted','evidence',jsonb_build_object('message_id','smoke','bank','santander','status','parsed'),'journal',jsonb_build_object('id','email:smoke','kind','expense','at',t,'debit','@expense','credit','c','amount','190.00','description','test')));
 perform public.finance_apply_gmail(u,ctx,ev);
 if (select balance from public.finance_balances where owner_id=u and account_id='c')<>190 then raise exception 'wrong debt'; end if;
 begin
  perform public.finance_apply_gmail(u,ctx,ev);
  raise exception 'stale preview accepted' using errcode='XX000';
 exception when serialization_failure then null; end;
 ctx:=public.finance_gmail_context(u);
 perform public.finance_apply_gmail(u,ctx,ev);
 if (select count(*) from public.finance_journals where owner_id=u and journal_id='email:smoke')<>1 then raise exception 'duplicate journal'; end if;
 if has_function_privilege('authenticated','public.finance_apply_gmail(uuid,jsonb,jsonb)','EXECUTE') then raise exception 'unexpected privilege'; end if;
end $$;
select 'GMAIL IMPORT SMOKE OK (rollback)' as result;
rollback;

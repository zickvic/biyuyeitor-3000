begin;
do $$
declare u uuid:=gen_random_uuid(); v uuid:=gen_random_uuid(); t timestamptz:=now()-interval '2 days'; req uuid; cmd jsonb; snap jsonb; result_row jsonb; old_balance numeric; new_id text; d date;
begin
 insert into auth.users(id,email) values(u,u::text||'@example.invalid'),(v,v::text||'@example.invalid');
 perform public.finance_initialize(u,t-interval '3 days','[{"id":"a","institution":"santander","kind":"asset","opening":"1000"},{"id":"c","institution":"santander","kind":"liability","payment_account":"a","opening":"500"}]');
 perform public.finance_initialize(v,t-interval '3 days','[{"id":"a","institution":"cash","kind":"asset","opening":"20"}]');
 -- Exact balance verification; no journal.
 req:=gen_random_uuid();snap:=public.finance_snapshot(u);cmd:='{"action":"balance","reason":"verified","account_id":"a","reported_balance":"1000","expected_balance":"1000","adjust":false}';
 result_row:=public.finance_reconciliation_write(u,snap,req,cmd);
 if result_row->>'journal_id' is not null or jsonb_array_length(public.finance_reconciliation_history(u))<>1 then raise exception 'verification failed';end if;
 -- Adjustment asset and liability, explicit confirmation and idempotency.
 req:=gen_random_uuid();cmd:='{"action":"balance","reason":"difference","account_id":"a","reported_balance":"990","expected_balance":"1000","adjust":true}';snap:=public.finance_snapshot(u);
 result_row:=public.finance_reconciliation_write(u,snap,req,cmd);perform public.finance_reconciliation_write(u,snap,req,cmd);
 if (select balance from public.finance_balances where owner_id=u and account_id='a')<>990 then raise exception 'asset adjustment failed';end if;
 begin perform public.finance_reconciliation_write(u,snap,gen_random_uuid(),cmd);raise exception 'stale accepted' using errcode='XX000';exception when serialization_failure then null;end;
 cmd:='{"action":"balance","reason":"difference","account_id":"c","reported_balance":"520","expected_balance":"500","adjust":true}';perform public.finance_reconciliation_write(u,public.finance_snapshot(u),gen_random_uuid(),cmd);
 if (select balance from public.finance_balances where owner_id=u and account_id='c')<>520 then raise exception 'liability adjustment failed';end if;
 -- Original purchase, correction and cancellation retain balanced physical journals.
 perform public.finance_post_journal(u,'manual:old','expense',t,'@expense','a',350,'old');
 req:=gen_random_uuid();cmd:=jsonb_build_object('action','correct','reason','wrong amount','journal_id','manual:old','journal',jsonb_build_object('kind','expense','at',t,'debit','@expense','credit','a','amount','150','description','corrected'));
 result_row:=public.finance_reconciliation_write(u,public.finance_snapshot(u),req,cmd);new_id:=result_row->>'replacement';
 if (select balance from public.finance_balances where owner_id=u and account_id='a')<>840 then raise exception 'correction balance failed';end if;
 perform public.finance_reconciliation_write(u,public.finance_snapshot(u),gen_random_uuid(),jsonb_build_object('action','cancel','reason','cancel','journal_id',new_id));
 if (select balance from public.finance_balances where owner_id=u and account_id='a')<>990 then raise exception 'cancellation balance failed';end if;
 -- Billing counts only the effective payment, not canceled originals.
 d:=(t at time zone 'America/Mexico_City')::date-1;
 perform public.finance_save_statement(u,'c',d,d+20,500,500);
 perform public.finance_post_journal(u,'manual:payment','card_payment',t,'c','a',100,'payment');
 if (public.finance_billing_cycles(u)->0->>'paid_observed')::numeric<>100 then raise exception 'payment not observed';end if;
 perform public.finance_reconciliation_write(u,public.finance_snapshot(u),gen_random_uuid(),'{"action":"cancel","reason":"cancel payment","journal_id":"manual:payment"}');
 if (public.finance_billing_cycles(u)->0->>'paid_observed')::numeric<>0 then raise exception 'canceled payment counted';end if;
 -- Review discard is terminal; link to existing journal without new entries; post corrected evidence.
 insert into public.finance_email_events(owner_id,message_id,bank,status,evidence) values(u,'discard-me','santander','review','{}'),(u,'link-me','santander','review','{"bank":"santander","transaction":{"kind":"card_purchase","currency":"MXN","amount":"10"}}'),(u,'post-me','santander','review','{}');
 perform public.finance_reconciliation_write(u,public.finance_snapshot(u),gen_random_uuid(),'{"action":"discard","reason":"not a movement","message_id":"discard-me"}');
 if (select status from public.finance_email_events where owner_id=u and message_id='discard-me')<>'discarded' then raise exception 'discard failed';end if;
 perform public.finance_post_journal(u,'manual:match','expense',t,'@expense','c',10,'matching');
 perform public.finance_reconciliation_write(u,public.finance_snapshot(u),gen_random_uuid(),'{"action":"link","reason":"already registered","message_id":"link-me","journal_id":"manual:match"}');
 if (select journal_id from public.finance_email_events where owner_id=u and message_id='link-me')<>'manual:match' then raise exception 'link failed';end if;
 perform public.finance_reconciliation_write(u,public.finance_snapshot(u),gen_random_uuid(),jsonb_build_object('action','post','reason','confirmed','message_id','post-me','journal',jsonb_build_object('kind','expense','at',t,'debit','@expense','credit','c','amount','20','description','confirmed')));
 if (select balance from public.finance_balances where owner_id=u and account_id='c')<>550 then raise exception 'review posting failed';end if;
 -- Closed yield period protection: neither cancellation nor replacement may rewrite it.
 perform public.finance_post_journal(u,'manual:closed','expense',t,'@expense','a',5,'closed');
 insert into public.finance_yield_reconciliations(owner_id,account_id,through,reported_balance,actual_yield) values(u,'a',(t at time zone 'America/Mexico_City')::date,985,0);
 begin perform public.finance_reconciliation_write(u,public.finance_snapshot(u),gen_random_uuid(),'{"action":"cancel","reason":"closed","journal_id":"manual:closed"}');raise exception 'closed period accepted' using errcode='XX000';exception when raise_exception then null;end;
 -- No cross-owner journal mutation and no authenticated write privileges.
 begin perform public.finance_reconciliation_write(v,public.finance_snapshot(v),gen_random_uuid(),'{"action":"cancel","reason":"other owner","journal_id":"manual:closed"}');raise exception 'cross owner accepted' using errcode='XX000';exception when raise_exception then null;end;
 if (select balance from public.finance_balances where owner_id=v and account_id='a')<>20 or jsonb_array_length(public.finance_reconciliation_history(v))<>0 or has_function_privilege('authenticated','public.finance_reconciliation_write(uuid,jsonb,uuid,jsonb)','EXECUTE') then raise exception 'owner isolation failed';end if;
 if exists(select 1 from public.finance_entries where owner_id=u group by journal_id having sum(debit)<>sum(credit) or count(*)<>2) then raise exception 'unbalanced journal';end if;
end $$;
select 'FINANCIAL RECONCILIATION SMOKE OK (rollback)' as result;
rollback;

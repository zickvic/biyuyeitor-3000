begin;
create table public.finance_card_settings (
 owner_id uuid not null,
 account_id text not null,
 name text not null check(length(trim(name)) between 1 and 200),
 credit_limit numeric not null check(credit_limit>0 and credit_limit<=999999999999.99 and credit_limit=round(credit_limit,2)),
 cutoff_date date,
 due_date date,
 primary key(owner_id,account_id),
 foreign key(owner_id,account_id) references public.finance_accounts(owner_id,account_id),
 check(due_date is null or cutoff_date is null or due_date>=cutoff_date)
);
alter table public.finance_card_settings enable row level security;
revoke all on public.finance_card_settings from public,anon,authenticated,service_role;
grant select on public.finance_card_settings to authenticated,service_role;
create policy owner_read on public.finance_card_settings for select to authenticated using(owner_id=(select auth.uid()));
create function public.finance_cards(p_owner uuid) returns jsonb language sql stable security definer set search_path='' as $$
 select coalesce(jsonb_agg(jsonb_build_object('id',a.account_id,'institution',a.institution,'last4',a.last4,'payment_account',a.payment_account,'name',coalesce(c.name,s.settings->'account_names'->>a.account_id,a.account_id),'credit_limit',c.credit_limit::text,'cutoff_date',c.cutoff_date,'due_date',c.due_date,'debt',b.balance::text) order by a.account_id),'[]'::jsonb)
 from public.finance_accounts a join public.finance_balances b using(owner_id,account_id) left join public.finance_card_settings c using(owner_id,account_id) left join public.finance_setup_settings s on s.owner_id=a.owner_id where a.owner_id=p_owner and a.kind='liability'
$$;
create function public.finance_save_card(p_owner uuid,p_id text,p_name text,p_limit numeric,p_cutoff date,p_due date,p_payment text,p_last4 text[],p_create boolean) returns void language plpgsql security definer set search_path='' as $$
declare bank text; old_bank text;
begin
 perform 1 from public.finance_profiles where owner_id=p_owner for update;
 if not found then raise exception 'unknown profile'; end if;
 if p_id is null or p_id !~ '^[a-z][a-z0-9_]{0,63}$' or p_name is null or length(trim(p_name)) not between 1 and 200 or p_limit is null or not (p_limit>0 and p_limit<=999999999999.99 and p_limit=round(p_limit,2)) or (p_due<p_cutoff) or p_create is null or p_last4 is null or cardinality(p_last4)=0 or exists(select 1 from unnest(p_last4) x where x is null or x !~ '^[0-9]{4}$') or cardinality(p_last4)<>(select count(distinct x) from unnest(p_last4) x) then raise exception 'invalid card'; end if;
 select institution into bank from public.finance_accounts where owner_id=p_owner and account_id=p_payment and kind='asset' and institution<>'cash';
 if not found then raise exception 'invalid payment account'; end if;
 if exists(select 1 from public.finance_accounts where owner_id=p_owner and institution=bank and kind='liability' and account_id<>p_id and last4 && p_last4) then raise exception 'duplicate card alias'; end if;
 if p_create then
  insert into public.finance_accounts(owner_id,account_id,institution,kind,last4,payment_account) values(p_owner,p_id,bank,'liability',p_last4,p_payment);
 else
  select institution into old_bank from public.finance_accounts where owner_id=p_owner and account_id=p_id and kind='liability';
  if not found or old_bank<>bank then raise exception 'invalid card or payment institution'; end if;
  update public.finance_accounts set last4=p_last4,payment_account=p_payment where owner_id=p_owner and account_id=p_id;
 end if;
 insert into public.finance_card_settings values(p_owner,p_id,trim(p_name),p_limit,p_cutoff,p_due) on conflict(owner_id,account_id) do update set name=excluded.name,credit_limit=excluded.credit_limit,cutoff_date=excluded.cutoff_date,due_date=excluded.due_date;
end $$;
revoke all on function public.finance_cards(uuid),public.finance_save_card(uuid,text,text,numeric,date,date,text,text[],boolean) from public,anon,authenticated,service_role;
grant execute on function public.finance_cards(uuid),public.finance_save_card(uuid,text,text,numeric,date,date,text,text[],boolean) to service_role;
commit;

begin;
-- Existing accounts retain their historical activation. New accounts may have a later opening.
alter table public.finance_accounts add column if not exists opened_at timestamptz;
alter table public.finance_accounts add column if not exists archived_at timestamptz;
create function public.finance_settings_view(p_owner uuid) returns jsonb language sql stable security definer set search_path='' as $$
 select jsonb_build_object('activated_at',p.activated_at,'accounts',coalesce((select jsonb_agg(jsonb_build_object('id',a.account_id,'institution',a.institution,'kind',a.kind,'last4',a.last4,'payment_account',a.payment_account,'name',coalesce(c.name,s.settings->'account_names'->>a.account_id,a.account_id),'opened_at',coalesce(a.opened_at,p.activated_at),'archived_at',a.archived_at) order by a.account_id) from public.finance_accounts a left join public.finance_card_settings c using(owner_id,account_id) where a.owner_id=p_owner and a.kind in ('asset','liability')),'[]'::jsonb),'own_names',coalesce(s.settings->'own_names','[]'::jsonb),'income_rules',coalesce(s.settings->'income_rules','[]'::jsonb)) from public.finance_profiles p left join public.finance_setup_settings s using(owner_id) where p.owner_id=p_owner
$$;
create function public.finance_settings_account(p_owner uuid,p_account jsonb,p_create boolean,p_at timestamptz,p_expected jsonb) returns void language plpgsql security definer set search_path='' as $$
declare aid text:=p_account->>'id'; bank text:=p_account->>'institution'; k text:=p_account->>'kind'; nm text:=trim(p_account->>'name'); pay text:=p_account->>'payment_account'; aliases text[]; n numeric:=(p_account->>'opening')::numeric; cutoff timestamptz; old public.finance_accounts%rowtype; jid text;
begin
 select activated_at into cutoff from public.finance_profiles where owner_id=p_owner for update;
 if not found or public.finance_snapshot(p_owner) is distinct from p_expected then raise exception 'stale account configuration' using errcode='40001'; end if;
 if aid is null or aid !~ '^[a-z][a-z0-9_]{0,63}$' or bank is null or bank !~ '^[a-z0-9_]{1,64}$' or k is null or k not in ('asset','liability') or nm is null or length(nm) not between 1 and 200 or p_create is null or n is null or not (n between 0 and 999999999999.99 and n=round(n,2)) or jsonb_typeof(p_account->'last4') is distinct from 'array' then raise exception 'invalid account'; end if;
 aliases:=array(select jsonb_array_elements_text(p_account->'last4'));
 if cardinality(aliases)>20 or exists(select 1 from unnest(aliases) x where x is null or x !~ '^[0-9]{4}$') or cardinality(aliases)<>(select count(distinct x) from unnest(aliases) x) then raise exception 'invalid aliases'; end if;
 if exists(select 1 from public.finance_accounts where owner_id=p_owner and account_id<>aid and regexp_replace(lower(institution),'[^a-z0-9]','','g')=regexp_replace(lower(bank),'[^a-z0-9]','','g') and kind=k and last4 && aliases) then raise exception 'duplicate account alias'; end if;
 if (k='asset' and pay is not null) or (k='liability' and not exists(select 1 from public.finance_accounts where owner_id=p_owner and account_id=pay and kind='asset' and institution=bank and archived_at is null)) then raise exception 'invalid payment account'; end if;
 if p_create then
  if p_at is null or p_at<cutoff or p_at>now() then raise exception 'invalid opening date'; end if;
  insert into public.finance_accounts(owner_id,account_id,institution,kind,last4,payment_account,opened_at) values(p_owner,aid,bank,k,aliases,pay,p_at);
  if n>0 then
   jid:='@opening:'||aid;
   insert into public.finance_journals(owner_id,journal_id,kind,occurred_at,description) values(p_owner,jid,'opening',p_at,'Incorporacion de cuenta');
   insert into public.finance_entries(owner_id,journal_id,line_no,account_id,debit,credit) values(p_owner,jid,1,case when k='asset' then aid else '@equity' end,n,0),(p_owner,jid,2,case when k='asset' then '@equity' else aid end,0,n);
  end if;
 else
  select * into old from public.finance_accounts where owner_id=p_owner and account_id=aid;
  if not found or old.kind<>k or old.institution<>bank or old.archived_at is not null or n<>0 or p_at is not null then raise exception 'invalid edit'; end if;
  update public.finance_accounts set last4=aliases,payment_account=pay where owner_id=p_owner and account_id=aid;
  update public.finance_card_settings set name=nm where owner_id=p_owner and account_id=aid;
 end if;
 insert into public.finance_setup_settings(owner_id,settings) values(p_owner,jsonb_build_object('account_names',jsonb_build_object(aid,nm),'own_names','[]'::jsonb,'income_rules','[]'::jsonb)) on conflict(owner_id) do update set settings=jsonb_set(finance_setup_settings.settings,'{account_names}',coalesce(finance_setup_settings.settings->'account_names','{}'::jsonb)||jsonb_build_object(aid,nm),true);
end $$;
create function public.finance_settings_identification(p_owner uuid,p_data jsonb) returns void language plpgsql security definer set search_path='' as $$
begin
 perform 1 from public.finance_profiles where owner_id=p_owner for update;
 if not found or jsonb_typeof(p_data->'own_names') is distinct from 'array' or jsonb_typeof(p_data->'income_rules') is distinct from 'array' then raise exception 'invalid settings'; end if;
 insert into public.finance_setup_settings(owner_id,settings) values(p_owner,jsonb_build_object('account_names','{}'::jsonb)||p_data) on conflict(owner_id) do update set settings=finance_setup_settings.settings||jsonb_build_object('own_names',p_data->'own_names','income_rules',p_data->'income_rules');
end $$;
-- Reject entries before a newly incorporated account's actual opening, including manual writes.
create function public.finance_account_opening_guard() returns trigger language plpgsql security definer set search_path='' as $$
begin
 if exists(select 1 from public.finance_accounts a join public.finance_journals j on j.owner_id=a.owner_id and j.journal_id=new.journal_id where a.owner_id=new.owner_id and a.account_id=new.account_id and (a.opened_at>j.occurred_at or a.archived_at is not null)) then raise exception 'movement predates account opening or account is archived'; end if;
 return new;
end $$;
create trigger finance_account_opening_guard before insert on public.finance_entries for each row execute function public.finance_account_opening_guard();
revoke all on function public.finance_settings_view(uuid),public.finance_settings_account(uuid,jsonb,boolean,timestamptz,jsonb),public.finance_settings_identification(uuid,jsonb),public.finance_account_opening_guard() from public,anon,authenticated,service_role;
grant execute on function public.finance_settings_view(uuid),public.finance_settings_account(uuid,jsonb,boolean,timestamptz,jsonb),public.finance_settings_identification(uuid,jsonb) to service_role;
create or replace function public.finance_save_card(p_owner uuid,p_id text,p_name text,p_limit numeric,p_cutoff date,p_due date,p_payment text,p_last4 text[],p_create boolean) returns void language plpgsql security definer set search_path='' as $$
declare bank text; old_bank text;
begin
 perform 1 from public.finance_profiles where owner_id=p_owner for update;
 if not found then raise exception 'unknown profile'; end if;
 if p_id is null or p_id !~ '^[a-z][a-z0-9_]{0,63}$' or p_name is null or length(trim(p_name)) not between 1 and 200 or p_limit is null or not (p_limit>0 and p_limit<=999999999999.99 and p_limit=round(p_limit,2)) or (p_due<p_cutoff) or p_create is null or p_last4 is null or exists(select 1 from unnest(p_last4) x where x is null or x !~ '^[0-9]{4}$') or cardinality(p_last4)<>(select count(distinct x) from unnest(p_last4) x) then raise exception 'invalid card'; end if;
 select institution into bank from public.finance_accounts where owner_id=p_owner and account_id=p_payment and kind='asset' and institution<>'cash' and archived_at is null;
 if not found then raise exception 'invalid payment account'; end if;
 if exists(select 1 from public.finance_accounts where owner_id=p_owner and institution=bank and kind='liability' and account_id<>p_id and last4 && p_last4) then raise exception 'duplicate card alias'; end if;
 if p_create then
  insert into public.finance_accounts(owner_id,account_id,institution,kind,last4,payment_account,opened_at) values(p_owner,p_id,bank,'liability',p_last4,p_payment,now());
 else
  select institution into old_bank from public.finance_accounts where owner_id=p_owner and account_id=p_id and kind='liability' and archived_at is null;
  if not found or old_bank<>bank then raise exception 'invalid card or payment institution'; end if;
  update public.finance_accounts set last4=p_last4,payment_account=p_payment where owner_id=p_owner and account_id=p_id;
 end if;
 insert into public.finance_card_settings values(p_owner,p_id,trim(p_name),p_limit,p_cutoff,p_due) on conflict(owner_id,account_id) do update set name=excluded.name,credit_limit=excluded.credit_limit,cutoff_date=excluded.cutoff_date,due_date=excluded.due_date;
end $$;


create function public.finance_settings_archive(p_owner uuid,p_id text,p_archive boolean,p_expected jsonb) returns void language plpgsql security definer set search_path='' as $$
declare a public.finance_accounts%rowtype;
begin
 perform 1 from public.finance_profiles where owner_id=p_owner for update;
 if not found or public.finance_snapshot(p_owner) is distinct from p_expected then raise exception 'stale account configuration' using errcode='40001'; end if;
 select * into a from public.finance_accounts where owner_id=p_owner and account_id=p_id and kind in ('asset','liability');
 if not found or p_archive is null then raise exception 'invalid account'; end if;
 if p_archive then
  if (select balance from public.finance_balances where owner_id=p_owner and account_id=p_id) is distinct from 0::numeric then raise exception 'nonzero balance'; end if;
  if exists(select 1 from public.finance_accounts where owner_id=p_owner and payment_account=p_id and archived_at is null) then raise exception 'active payment account'; end if;
  update public.finance_accounts set archived_at=coalesce(archived_at,now()) where owner_id=p_owner and account_id=p_id;
 else
  if a.payment_account is not null and exists(select 1 from public.finance_accounts where owner_id=p_owner and account_id=a.payment_account and archived_at is not null) then raise exception 'payment account archived'; end if;
  update public.finance_accounts set archived_at=null where owner_id=p_owner and account_id=p_id;
 end if;
end $$;
revoke all on function public.finance_settings_archive(uuid,text,boolean,jsonb) from public,anon,authenticated,service_role;
grant execute on function public.finance_settings_archive(uuid,text,boolean,jsonb) to service_role;

create or replace function public.finance_cards(p_owner uuid) returns jsonb language sql stable security definer set search_path='' as $$
 select coalesce(jsonb_agg(jsonb_build_object('id',a.account_id,'institution',a.institution,'last4',a.last4,'payment_account',a.payment_account,'name',coalesce(c.name,s.settings->'account_names'->>a.account_id,a.account_id),'credit_limit',c.credit_limit::text,'cutoff_date',c.cutoff_date,'due_date',c.due_date,'debt',b.balance::text) order by a.account_id),'[]'::jsonb)
 from public.finance_accounts a join public.finance_balances b using(owner_id,account_id) left join public.finance_card_settings c using(owner_id,account_id) left join public.finance_setup_settings s on s.owner_id=a.owner_id where a.owner_id=p_owner and a.kind='liability' and a.archived_at is null
$$;

commit;

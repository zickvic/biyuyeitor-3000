begin;
create table public.finance_profiles (
 owner_id uuid primary key references auth.users(id),
 activated_at timestamptz not null,
 currency text not null default 'MXN' check (currency = 'MXN')
);
create table public.finance_accounts (
 owner_id uuid not null references public.finance_profiles(owner_id),
 account_id text not null check (length(account_id)>0),
 institution text not null,
 kind text not null check (kind in ('asset','liability','equity','expense','income')),
 last4 text[] not null default '{}',
 payment_account text,
 primary key (owner_id, account_id),
 foreign key (owner_id,payment_account) references public.finance_accounts(owner_id,account_id),
 check ((account_id='@equity' and kind='equity') or (account_id='@expense' and kind='expense') or (account_id='@income' and kind='income') or (left(account_id,1)<>'@' and kind in ('asset','liability'))),
 check (payment_account is null or (kind='liability' and payment_account<>account_id))
);
create table public.finance_journals (
 owner_id uuid not null references public.finance_profiles(owner_id),
 journal_id text not null check (length(journal_id)>0),
 kind text not null check (kind in ('opening','expense','income','yield','transfer','card_payment')),
 occurred_at timestamptz not null,
 description text not null default '',
 created_at timestamptz not null default now(),
 primary key (owner_id,journal_id)
);
create table public.finance_entries (
 owner_id uuid not null,
 journal_id text not null,
 line_no smallint not null check (line_no in (1,2)),
 account_id text not null,
 debit numeric not null default 0,
 credit numeric not null default 0,
 primary key (owner_id,journal_id,line_no),
 foreign key (owner_id,journal_id) references public.finance_journals(owner_id,journal_id),
 foreign key (owner_id,account_id) references public.finance_accounts(owner_id,account_id),
 check (debit between 0 and 999999999999.99 and credit between 0 and 999999999999.99 and debit=round(debit,2) and credit=round(credit,2)),
 check ((debit>0 and credit=0) or (credit>0 and debit=0))
);
create table public.finance_email_events (
 owner_id uuid not null references public.finance_profiles(owner_id),
 message_id text not null,
 bank text,
 evidence jsonb not null default '{}'::jsonb,
 status text not null check (status in ('review','historical','posted')),
 reason text,
 journal_id text,
 primary key (owner_id,message_id),
 foreign key (owner_id,journal_id) references public.finance_journals(owner_id,journal_id),
 check ((status='posted')=(journal_id is not null))
);
create table public.finance_bank_references (
 owner_id uuid not null,
 bank text not null,
 operation_kind text not null,
 reference text not null,
 journal_id text not null,
 primary key(owner_id,bank,operation_kind,reference),
 foreign key(owner_id,journal_id) references public.finance_journals(owner_id,journal_id)
);
create index finance_entries_account_idx on public.finance_entries(owner_id,account_id);
create index finance_events_journal_idx on public.finance_email_events(owner_id,journal_id);
create index finance_journals_date_idx on public.finance_journals(owner_id,occurred_at);
-- Client roles can only read their own records. Backend mutations use narrowly scoped RPCs.
do $$ declare t text; begin
 foreach t in array array['finance_profiles','finance_accounts','finance_journals','finance_entries','finance_email_events','finance_bank_references'] loop
  execute format('alter table public.%I enable row level security',t);
  execute format('revoke all on public.%I from public, anon, authenticated, service_role',t);
  execute format('grant select on public.%I to authenticated, service_role',t);
  execute format('create policy owner_read on public.%I for select to authenticated using (owner_id = (select auth.uid()))',t);
 end loop;
end $$;
-- A journal is always created with exactly two equal, opposite entries. No direct API writes.
create function public.finance_post_journal(p_owner uuid,p_id text,p_kind text,p_at timestamptz,p_debit text,p_credit text,p_amount numeric,p_description text default '') returns text
language plpgsql security definer set search_path = '' as $$
declare a text; b text; cutoff timestamptz; old public.finance_journals%rowtype;
begin
 select activated_at into cutoff from public.finance_profiles where owner_id=p_owner for update;
 if not found then raise exception 'unknown profile'; end if;
 if p_id is null or p_id='' or p_at is null or p_at<cutoff or p_amount is null or not (p_amount>0 and p_amount<=999999999999.99 and p_amount=round(p_amount,2)) or p_debit is null or p_credit is null or p_debit=p_credit then raise exception 'invalid journal'; end if;
 select kind into a from public.finance_accounts where owner_id=p_owner and account_id=p_debit;
 select kind into b from public.finance_accounts where owner_id=p_owner and account_id=p_credit;
 if a is null or b is null or not coalesce(case p_kind
  when 'opening' then p_at=cutoff and ((a='asset' and b='equity' and p_id='@opening:'||p_debit) or (a='equity' and b='liability' and p_id='@opening:'||p_credit))
  when 'expense' then a='expense' and b in ('asset','liability')
  when 'income' then a='asset' and b='income'
  when 'yield' then a='asset' and b='income'
  when 'transfer' then a='asset' and b='asset'
  when 'card_payment' then a='liability' and b='asset'
  else false end,false) or (p_kind<>'opening' and left(p_id,1)='@') then raise exception 'invalid posting accounts or kind'; end if;
 select * into old from public.finance_journals where owner_id=p_owner and journal_id=p_id;
 if found then
  if old.kind=p_kind and old.occurred_at=p_at and old.description=coalesce(p_description,'') and (select count(*) from public.finance_entries where owner_id=p_owner and journal_id=p_id)=2 and exists(select 1 from public.finance_entries where owner_id=p_owner and journal_id=p_id and line_no=1 and account_id=p_debit and debit=p_amount and credit=0) and exists(select 1 from public.finance_entries where owner_id=p_owner and journal_id=p_id and line_no=2 and account_id=p_credit and credit=p_amount and debit=0) then return p_id; end if;
  raise exception 'conflicting journal id';
 end if;
 insert into public.finance_journals(owner_id,journal_id,kind,occurred_at,description) values(p_owner,p_id,p_kind,p_at,coalesce(p_description,''));
 insert into public.finance_entries(owner_id,journal_id,line_no,account_id,debit,credit) values(p_owner,p_id,1,p_debit,p_amount,0),(p_owner,p_id,2,p_credit,0,p_amount);
 return p_id;
end $$;
revoke all on function public.finance_post_journal(uuid,text,text,timestamptz,text,text,numeric,text) from public,anon,authenticated,service_role;
grant execute on function public.finance_post_journal(uuid,text,text,timestamptz,text,text,numeric,text) to service_role;
-- Atomic posting and evidence linking, with strict replay conflict detection.
create function public.finance_post_email(p_owner uuid,p_id text,p_kind text,p_at timestamptz,p_debit text,p_credit text,p_amount numeric,p_description text,p_message_id text,p_bank text,p_evidence jsonb,p_operation_kind text default null,p_reference text default null) returns text
language plpgsql security definer set search_path='' as $$
declare old public.finance_email_events%rowtype; prior text;
begin
 if coalesce(p_message_id,'')='' or coalesce(p_bank,'')='' or p_evidence is null or jsonb_typeof(p_evidence)<>'object' or ((p_reference is null)<>(p_operation_kind is null)) or p_reference='' or p_operation_kind='' then raise exception 'invalid email evidence'; end if;
 perform 1 from public.finance_profiles where owner_id=p_owner for update;
 if not found then raise exception 'unknown profile'; end if;
 select * into old from public.finance_email_events where owner_id=p_owner and message_id=p_message_id;
 if found and (old.evidence<>p_evidence or old.bank is distinct from p_bank or (old.journal_id is not null and old.journal_id<>p_id) or old.status='historical') then raise exception 'conflicting email evidence'; end if;
 if p_reference is not null then
  select journal_id into prior from public.finance_bank_references where owner_id=p_owner and bank=p_bank and operation_kind=p_operation_kind and reference=p_reference;
  if found and prior<>p_id then raise exception 'conflicting bank reference'; end if;
 end if;
 perform public.finance_post_journal(p_owner,p_id,p_kind,p_at,p_debit,p_credit,p_amount,p_description);
 insert into public.finance_email_events(owner_id,message_id,bank,evidence,status,journal_id) values(p_owner,p_message_id,p_bank,p_evidence,'posted',p_id)
 on conflict(owner_id,message_id) do update set status='posted',reason=null,journal_id=excluded.journal_id;
 if p_reference is not null then insert into public.finance_bank_references values(p_owner,p_bank,p_operation_kind,p_reference,p_id) on conflict do nothing; end if;
 return p_id;
end $$;
revoke all on function public.finance_post_email(uuid,text,text,timestamptz,text,text,numeric,text,text,text,jsonb,text,text) from public,anon,authenticated,service_role;
grant execute on function public.finance_post_email(uuid,text,text,timestamptz,text,text,numeric,text,text,text,jsonb,text,text) to service_role;
create view public.finance_balances with (security_invoker=true) as
 select a.owner_id,a.account_id,a.institution,a.kind,coalesce(sum(case when a.kind='liability' then e.credit-e.debit else e.debit-e.credit end),0) as balance
 from public.finance_accounts a left join public.finance_entries e on e.owner_id=a.owner_id and e.account_id=a.account_id
 where a.kind in ('asset','liability') group by a.owner_id,a.account_id,a.institution,a.kind;
revoke all on public.finance_balances from public,anon,authenticated,service_role;
grant select on public.finance_balances to authenticated,service_role;
commit;

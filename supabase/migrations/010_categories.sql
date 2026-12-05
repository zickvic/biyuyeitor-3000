begin;
create table public.finance_categories (
 owner_id uuid not null references public.finance_profiles(owner_id), id bigint generated always as identity, name text not null check(length(trim(name)) between 1 and 60), kind text not null check(kind in ('expense','income')), color text not null check(color ~ '^#[0-9a-fA-F]{6}$'), icon text not null check(icon in ('tag','food','car','home','shopping','health','fun','work','other')), primary key(owner_id,id)
);
create unique index finance_categories_name_idx on public.finance_categories(owner_id,kind,lower(name));
create table public.finance_category_rules (
 owner_id uuid not null, id bigint generated always as identity, category_id bigint not null, pattern text not null check(length(trim(pattern)) between 2 and 120), priority integer not null check(priority between 0 and 1000), primary key(owner_id,id), foreign key(owner_id,category_id) references public.finance_categories(owner_id,id), unique(owner_id,category_id,pattern)
);
create table public.finance_category_assignments (
 owner_id uuid not null, journal_id text not null, category_id bigint, primary key(owner_id,journal_id), foreign key(owner_id,journal_id) references public.finance_journals(owner_id,journal_id), foreign key(owner_id,category_id) references public.finance_categories(owner_id,id)
);
do $$ declare t text; begin foreach t in array array['finance_categories','finance_category_rules','finance_category_assignments'] loop
 execute format('alter table public.%I enable row level security',t);
 execute format('revoke all on public.%I from public,anon,authenticated,service_role',t);
 execute format('grant select on public.%I to authenticated,service_role',t);
 execute format('create policy owner_read on public.%I for select to authenticated using (owner_id=auth.uid())',t);
end loop; end $$;
create function public.finance_category_metadata(p_owner uuid) returns jsonb language sql security definer set search_path='' as $$
 select jsonb_build_object('categories',coalesce((select jsonb_agg(to_jsonb(c)-'owner_id' order by c.name) from public.finance_categories c where owner_id=p_owner),'[]'::jsonb),'rules',coalesce((select jsonb_agg(to_jsonb(r)-'owner_id' order by r.priority,r.id) from public.finance_category_rules r where owner_id=p_owner),'[]'::jsonb),'assignments',coalesce((select jsonb_agg(to_jsonb(a)-'owner_id') from public.finance_category_assignments a where owner_id=p_owner),'[]'::jsonb))
$$;
create function public.finance_create_category(p_owner uuid,p_name text,p_kind text,p_color text,p_icon text) returns bigint language sql security definer set search_path='' as $$ insert into public.finance_categories(owner_id,name,kind,color,icon) values(p_owner,trim(p_name),p_kind,p_color,p_icon) returning id $$;
create function public.finance_create_category_rule(p_owner uuid,p_category bigint,p_pattern text,p_priority integer) returns bigint language sql security definer set search_path='' as $$ insert into public.finance_category_rules(owner_id,category_id,pattern,priority) values(p_owner,p_category,p_pattern,p_priority) returning id $$;
create function public.finance_remove_category_rule(p_owner uuid,p_id bigint) returns void language sql security definer set search_path='' as $$ delete from public.finance_category_rules where owner_id=p_owner and id=p_id $$;
create function public.finance_assign_category(p_owner uuid,p_journal text,p_category bigint,p_auto boolean) returns void language plpgsql security definer set search_path='' as $$
declare k text; begin
 select kind into k from public.finance_journals where owner_id=p_owner and journal_id=p_journal;
 if k is null or k not in ('expense','income') then raise exception 'invalid journal'; end if;
 if p_auto then delete from public.finance_category_assignments where owner_id=p_owner and journal_id=p_journal; return; end if;
 if p_category is not null and not exists(select 1 from public.finance_categories where owner_id=p_owner and id=p_category and kind=k) then raise exception 'invalid category'; end if;
 insert into public.finance_category_assignments(owner_id,journal_id,category_id) values(p_owner,p_journal,p_category) on conflict(owner_id,journal_id) do update set category_id=excluded.category_id;
end $$;
do $$ declare f text; begin foreach f in array array['finance_category_metadata(uuid)','finance_create_category(uuid,text,text,text,text)','finance_create_category_rule(uuid,bigint,text,integer)','finance_remove_category_rule(uuid,bigint)','finance_assign_category(uuid,text,bigint,boolean)'] loop execute 'revoke all on function public.'||f||' from public,anon,authenticated,service_role'; execute 'grant execute on function public.'||f||' to service_role'; end loop; end $$;
commit;

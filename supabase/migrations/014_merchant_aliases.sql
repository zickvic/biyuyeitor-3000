begin;
alter table public.finance_category_rules add column display_name text check (display_name is null or length(trim(display_name)) between 1 and 80);
create function public.finance_create_category_rule_alias(p_owner uuid,p_category bigint,p_pattern text,p_priority integer,p_display_name text) returns bigint language sql security definer set search_path='' as $$
 insert into public.finance_category_rules(owner_id,category_id,pattern,priority,display_name) values(p_owner,p_category,p_pattern,p_priority,nullif(trim(p_display_name),'')) returning id
$$;
create function public.finance_edit_category_rule_alias(p_owner uuid,p_id bigint,p_category bigint,p_pattern text,p_priority integer,p_display_name text) returns void language plpgsql security definer set search_path='' as $$
begin
 update public.finance_category_rules set category_id=p_category,pattern=p_pattern,priority=p_priority,display_name=nullif(trim(p_display_name),'') where owner_id=p_owner and id=p_id;
 if not found then raise exception 'invalid rule'; end if;
end $$;
revoke all on function public.finance_create_category_rule_alias(uuid,bigint,text,integer,text),public.finance_edit_category_rule_alias(uuid,bigint,bigint,text,integer,text) from public,anon,authenticated,service_role;
grant execute on function public.finance_create_category_rule_alias(uuid,bigint,text,integer,text),public.finance_edit_category_rule_alias(uuid,bigint,bigint,text,integer,text) to service_role;
commit;

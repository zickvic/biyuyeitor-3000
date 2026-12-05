begin;
create function public.finance_edit_category(p_owner uuid,p_id bigint,p_name text,p_kind text,p_color text,p_icon text) returns void language plpgsql security definer set search_path='' as $$
begin
 update public.finance_categories set name=trim(p_name),color=p_color,icon=p_icon where owner_id=p_owner and id=p_id and kind=p_kind;
 if not found then raise exception 'invalid category or immutable kind'; end if;
end $$;
create function public.finance_edit_category_rule(p_owner uuid,p_id bigint,p_category bigint,p_pattern text,p_priority integer) returns void language plpgsql security definer set search_path='' as $$
begin
 update public.finance_category_rules set category_id=p_category,pattern=p_pattern,priority=p_priority where owner_id=p_owner and id=p_id;
 if not found then raise exception 'invalid rule'; end if;
end $$;
revoke all on function public.finance_edit_category(uuid,bigint,text,text,text,text),public.finance_edit_category_rule(uuid,bigint,bigint,text,integer) from public,anon,authenticated,service_role;
grant execute on function public.finance_edit_category(uuid,bigint,text,text,text,text),public.finance_edit_category_rule(uuid,bigint,bigint,text,integer) to service_role;
commit;

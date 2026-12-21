-- Additive migration for existing Supabase projects. Run before enabling hybrid mode.
-- PostgreSQL full-text ranking is not BM25. Existing sources and embeddings stay intact.
begin;

create or replace function public.match_knowledge_keyword_table(
  p_table_name text, query_text text, match_count integer, embedding_model text
)
returns table(name text, section text, content text, keyword_rank double precision)
language plpgsql stable set search_path = public, extensions as $$
declare keyword_query tsquery;
begin
  if not exists(select 1 from public.knowledge_tables t where t.name = p_table_name) then
    raise exception 'Knowledge table is not registered';
  end if;

  -- OR together the normalized query terms so conversational filler does not
  -- require every term to occur in the same document. Stop-word-only queries
  -- have no keyword candidates; vector search still runs.
  select string_agg(quote_literal(term), ' | ')::tsquery into keyword_query
  from unnest(tsvector_to_array(to_tsvector('english'::regconfig, coalesce(query_text, '')))) as terms(term);
  if keyword_query is null or numnode(keyword_query) = 0 then
    return;
  end if;

  return query execute format($sql$
    select d.name, d.section, d.content,
      ts_rank_cd(to_tsvector('english'::regconfig, d.name || ' ' || d.section || ' ' || d.content), $1)::double precision as keyword_rank
    from public.%I d
    join public.source_versions v on v.id = d.source_version_id
    join public.sources s on s.id = v.source_id
    where v.status = 'active' and s.table_name = $2
      and v.embedding_model = $3 and v.embedding_dimension = 768
      and to_tsvector('english'::regconfig, d.name || ' ' || d.section || ' ' || d.content) @@ $1
    order by keyword_rank desc, d.id asc
    limit $4
  $sql$, p_table_name)
  using keyword_query, p_table_name, embedding_model, least(greatest(coalesce(match_count, 8), 1), 20);
end $$;

-- Build a GIN index on every currently registered table. New tables need the
-- same index; see the table template in the README.
do $$
declare table_name text;
begin
  for table_name in select t.name from public.knowledge_tables t loop
    execute format(
      'create index if not exists %I on public.%I using gin (to_tsvector(''english''::regconfig, name || '' '' || section || '' '' || content))',
      'knowledge_fts_' || substr(md5(table_name), 1, 20), table_name
    );
  end loop;
end $$;

revoke all on function public.match_knowledge_keyword_table(text,text,integer,text) from public, anon, authenticated;
grant execute on function public.match_knowledge_keyword_table(text,text,integer,text) to service_role;
commit;

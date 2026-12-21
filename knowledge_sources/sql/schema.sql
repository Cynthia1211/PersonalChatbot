begin;
-- Run once in Supabase SQL Editor. Existing whole-document rows are preserved
-- as knowledge_documents_legacy; new sections must be imported explicitly.
create schema if not exists extensions;
create extension if not exists vector with schema extensions;

do $$
begin
  if to_regclass('public.knowledge_documents') is not null
     and not exists (select 1 from information_schema.columns where table_schema = 'public' and table_name = 'knowledge_documents' and column_name = 'source_version_id') then
    if to_regclass('public.knowledge_documents_legacy') is not null then
      raise exception 'Both old and legacy tables exist; review before migrating';
    end if;
    alter table public.knowledge_documents rename to knowledge_documents_legacy;
  end if;
end $$;

create table if not exists public.sources (
  id text primary key,
  current_version integer not null check (current_version > 0),
  created_at timestamptz not null default now()
);
create table if not exists public.source_versions (
  id bigint generated always as identity primary key,
  source_id text not null references public.sources(id),
  version_number integer not null check (version_number > 0),
  status text not null check (status in ('active', 'superseded')),
  content_sha256 text not null,
  embedding_model text not null,
  embedding_dimension integer not null,
  created_at timestamptz not null default now(),
  unique (source_id, version_number)
);
create unique index if not exists source_versions_one_active on public.source_versions(source_id) where status = 'active';
create table if not exists public.knowledge_documents (
  id bigint generated always as identity primary key,
  source_version_id bigint not null references public.source_versions(id),
  name text not null,
  section text not null,
  content text not null,
  embedding extensions.vector(768) not null,
  unique (source_version_id, section)
);

alter table public.sources enable row level security;
alter table public.source_versions enable row level security;
alter table public.knowledge_documents enable row level security;
revoke all on public.sources, public.source_versions, public.knowledge_documents from anon, authenticated;

alter table public.sources add column if not exists table_name text not null default 'knowledge_documents';

-- Only tables registered here may be used by the new RPCs.
create table if not exists public.knowledge_tables (name text primary key);
insert into public.knowledge_tables(name) values ('knowledge_documents') on conflict do nothing;
alter table public.knowledge_tables enable row level security;
revoke all on public.knowledge_tables from public, anon, authenticated;
grant select on public.knowledge_tables to service_role;

create or replace function public.save_source_version_for_table(p_table_name text, p_source_id text, p_mode text, p_expected_version integer, p_content_sha256 text, p_embedding_model text, p_embedding_dimension integer, p_chunks jsonb)
returns integer language plpgsql set search_path = public, extensions as $$
declare current_num integer; old_table text; next_num integer; version_id bigint; item jsonb;
begin
  if not exists(select 1 from knowledge_tables where name = p_table_name) then raise exception 'Knowledge table is not registered'; end if;
  if p_source_id is null or btrim(p_source_id) = '' or p_mode not in ('insert','update') or p_chunks is null or jsonb_typeof(p_chunks) <> 'array' or jsonb_array_length(p_chunks) = 0 or p_embedding_model not in ('gemini-embedding-001','gemini-embedding-2') or p_embedding_dimension <> 768 then raise exception 'Invalid source version payload'; end if;
  perform pg_advisory_xact_lock(hashtextextended(p_source_id, 0));
  select current_version, table_name into current_num, old_table from sources where id = p_source_id for update;
  if p_mode = 'insert' then
    if current_num is not null then raise exception 'Source already exists'; end if;
    next_num := 1;
    insert into sources(id,current_version,table_name) values(p_source_id,next_num,p_table_name);
  else
    if current_num is null or current_num is distinct from p_expected_version then raise exception 'Source changed or does not exist'; end if;
    if old_table is distinct from p_table_name then raise exception 'Source belongs to a different table'; end if;
    if exists(select 1 from source_versions where source_id=p_source_id and version_number=current_num and content_sha256=p_content_sha256 and embedding_model=p_embedding_model and embedding_dimension=p_embedding_dimension) then raise exception 'Source is unchanged'; end if;
    next_num := current_num + 1;
    update source_versions set status='superseded' where source_id=p_source_id and status='active';
    update sources set current_version=next_num where id=p_source_id;
  end if;
  insert into source_versions(source_id,version_number,status,content_sha256,embedding_model,embedding_dimension)
    values(p_source_id,next_num,'active',p_content_sha256,p_embedding_model,p_embedding_dimension) returning id into version_id;
  for item in select * from jsonb_array_elements(p_chunks) loop
    execute format('insert into public.%I(source_version_id,name,section,content,embedding) values ($1,$2,$3,$4,$5::extensions.vector)',p_table_name)
      using version_id,item->>'name',item->>'section',item->>'content',(item->'embedding')::text;
  end loop;
  return next_num;
end $$;

create or replace function public.match_knowledge_table(p_table_name text, query_embedding extensions.vector(768), match_count integer, embedding_model text)
returns table(name text, section text, content text, similarity double precision)
language plpgsql stable set search_path = public, extensions as $$
begin
  if not exists(select 1 from knowledge_tables t where t.name=p_table_name) then raise exception 'Knowledge table is not registered'; end if;
  return query execute format('select d.name,d.section,d.content,1-(d.embedding <=> $1) as similarity from public.%I d join public.source_versions v on v.id=d.source_version_id join public.sources s on s.id=v.source_id where v.status=''active'' and s.table_name=$2 and v.embedding_model=$3 and v.embedding_dimension=768 order by d.embedding <=> $1 limit $4',p_table_name)
  using query_embedding,p_table_name,embedding_model,least(greatest(match_count,1),20);
end $$;
revoke all on function public.save_source_version_for_table(text,text,text,integer,text,text,integer,jsonb) from public, anon, authenticated;
revoke all on function public.match_knowledge_table(text,extensions.vector,integer,text) from public, anon, authenticated;
grant execute on function public.save_source_version_for_table(text,text,text,integer,text,text,integer,jsonb) to service_role;
grant execute on function public.match_knowledge_table(text,extensions.vector,integer,text) to service_role;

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

-- The service role accesses tables through the backend only.
grant select, insert, update on public.sources, public.source_versions, public.knowledge_documents to service_role;
grant usage, select on all sequences in schema public to service_role;
commit;

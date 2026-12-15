WITH readable AS (
    SELECT c.oid, c.relname AS name, c.relkind, n.nspname AS schema
    FROM pg_catalog.pg_class c
    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public'
      AND c.relkind IN ('r', 'p', 'v', 'm')
      AND NOT c.relispartition
      AND has_schema_privilege(n.oid, 'USAGE')
      AND has_table_privilege(c.oid, 'SELECT')
)
SELECT t.schema, t.name,
       CASE t.relkind
           WHEN 'p' THEN 'Table partitionnée'
           WHEN 'v' THEN 'Vue'
           WHEN 'm' THEN 'Vue matérialisée'
           ELSE 'Table'
       END AS kind,
       obj_description(t.oid, 'pg_class') AS description,
       COALESCE((
           SELECT json_agg(json_build_object(
               'name', a.attname,
               'type', format_type(a.atttypid, a.atttypmod),
               'nullable', NOT a.attnotnull,
               'description', col_description(t.oid, a.attnum)
           ) ORDER BY a.attnum)
           FROM pg_catalog.pg_attribute a
           WHERE a.attrelid = t.oid AND a.attnum > 0 AND NOT a.attisdropped
       ), '[]'::json) AS columns,
       COALESCE((
           SELECT json_agg(json_build_object(
               'name', k.conname,
               'kind', k.contype,
               'definition', pg_get_constraintdef(k.oid)
           ) ORDER BY k.conname)
           FROM pg_catalog.pg_constraint k
           WHERE k.conrelid = t.oid AND k.contype IN ('p', 'u', 'f')
             AND (k.contype <> 'f' OR EXISTS (
                 SELECT FROM readable target WHERE target.oid = k.confrelid
             ))
       ), '[]'::json) AS constraints
FROM readable t
ORDER BY t.schema, t.name

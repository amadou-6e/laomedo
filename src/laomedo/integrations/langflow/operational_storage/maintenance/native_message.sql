-- Classify display and history structure without selecting a stored value.
WITH RECURSIVE messages AS MATERIALIZED (
    SELECT id, CASE
        WHEN properties IS NULL THEN 'null'
        WHEN typeof(properties) = 'text' AND instr(properties, char(0)) = 0
             AND instr(properties, '\u0000') = 0
             AND json_valid(properties) THEN properties
        ELSE 'false'
    END AS props, CASE
        WHEN content_blocks IS NULL THEN 'null'
        WHEN typeof(content_blocks) = 'text' AND instr(content_blocks, char(0)) = 0
             AND instr(content_blocks, '\u0000') = 0
             AND json_valid(content_blocks) THEN content_blocks
        ELSE 'false'
    END AS contents
    FROM message
),
blocks(id, block) AS (
    SELECT m.id, CASE WHEN b.type = 'object' THEN b.value ELSE 'false' END
    FROM messages m, json_each(m.contents) b
    WHERE json_type(m.contents) = 'array'
    UNION ALL
    SELECT p.id, CASE WHEN b.type = 'object' THEN b.value ELSE 'false' END
    FROM blocks p, json_each(p.block, '$.contents') b
    WHERE json_type(p.block, '$.contents') = 'array'
),
invalid_blocks AS (
    SELECT id FROM blocks
    WHERE json_type(block) IS NOT 'object'
       OR COALESCE(block ->> '$.type','') NOT IN ('group','text','reasoning','usage')
       OR COALESCE(json_type(block,'$.contents'),'array') <> 'array'
       OR COALESCE(json_type(block,'$.header'),'null') NOT IN ('object','null')
       OR (block ->> '$.type' IN ('text','usage') AND COALESCE(json_array_length(block,'$.contents'),0) <> 0)
       OR (block ->> '$.type' = 'text' AND json_type(block,'$.text') IS NOT 'text')
       OR (block ->> '$.type' = 'group' AND json_type(block,'$.title') IS NOT 'text')
       OR EXISTS (
           SELECT 1 FROM json_each(block,'$.header')
           WHERE key IS NOT NULL AND (key NOT IN ('title','icon') OR type NOT IN ('text','null'))
       )
       OR EXISTS (
           SELECT 1 FROM json_each(block) f
           WHERE CASE f.key
               WHEN 'type' THEN f.type <> 'text'
               WHEN 'id' THEN f.type NOT IN ('text','null')
               WHEN 'duration' THEN f.type NOT IN ('integer','null') OR f.atom < 0
               WHEN 'header' THEN 0
               WHEN 'contents' THEN 0
               WHEN 'title' THEN block ->> '$.type' <> 'group' OR f.type <> 'text'
               WHEN 'allow_markdown' THEN block ->> '$.type' <> 'group' OR f.type NOT IN ('true','false')
               WHEN 'media_url' THEN block ->> '$.type' <> 'group' OR (
                   f.type <> 'null' AND (f.type <> 'array' OR json_array_length(block,'$.media_url') <> 0)
               )
               WHEN 'text' THEN block ->> '$.type' NOT IN ('text','reasoning') OR f.type <> 'text'
               WHEN 'input_tokens' THEN block ->> '$.type' <> 'usage' OR f.type NOT IN ('integer','null') OR f.atom < 0
               WHEN 'output_tokens' THEN block ->> '$.type' <> 'usage' OR f.type NOT IN ('integer','null') OR f.atom < 0
               WHEN 'model' THEN block ->> '$.type' <> 'usage' OR f.type NOT IN ('text','null')
               ELSE 1
           END
       )
)
SELECT count(*) FROM messages m
WHERE json_type(m.props) NOT IN ('object','null')
   OR json_type(m.contents) NOT IN ('array','null')
   OR EXISTS (
       SELECT 1 FROM json_each(m.props)
       WHERE key IS NOT NULL AND CASE
           WHEN key IN ('text_color','background_color','icon') THEN type NOT IN ('text','null')
           WHEN key IN ('edited','allow_markdown') THEN type NOT IN ('true','false')
           WHEN key = 'positive_feedback' THEN type NOT IN ('true','false','null')
           WHEN key = 'state' THEN type <> 'text' OR atom NOT IN ('partial','complete')
           WHEN key = 'build_duration' THEN type NOT IN ('integer','real','null') OR atom < 0
           WHEN key = 'targets' THEN type <> 'array' OR json_array_length(m.props,'$.targets') <> 0
           WHEN key IN ('source','usage') THEN type NOT IN ('object','null')
           ELSE 1
       END
   )
   OR EXISTS (
       SELECT 1 FROM json_each(m.props,'$.source')
       WHERE key IS NOT NULL AND (key NOT IN ('id','display_name','source') OR type NOT IN ('text','null'))
   )
   OR EXISTS (
       SELECT 1 FROM json_each(m.props,'$.usage')
       WHERE key IS NOT NULL AND (
           key NOT IN ('input_tokens','output_tokens','total_tokens')
           OR type NOT IN ('integer','null') OR atom < 0
       )
   )
   OR EXISTS (
       SELECT 1 FROM json_tree(m.props) WHERE parent IS NOT NULL
       GROUP BY parent, key HAVING count(*) > 1
   )
   OR EXISTS (
       SELECT 1 FROM json_tree(m.contents) WHERE parent IS NOT NULL
       GROUP BY parent, key HAVING count(*) > 1
   )
   OR EXISTS (SELECT 1 FROM invalid_blocks b WHERE b.id = m.id)

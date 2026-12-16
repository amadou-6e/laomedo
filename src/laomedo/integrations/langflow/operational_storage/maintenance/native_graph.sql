-- Bound input is the installed public component catalog, never a saved template.
WITH graphs AS MATERIALIZED (
    SELECT id, CASE
        WHEN data IS NULL THEN 'null'
        WHEN typeof(data) = 'text' AND instr(data, char(0)) = 0 AND json_valid(data) THEN data
        ELSE 'false'
    END AS graph
    FROM flow
),
definitions AS (
    SELECT key AS kind, value AS definition, CASE
        WHEN key IN ('LaomedoCodexAgent','LaomedoClaudeAgent','LaomedoOpenCodeAgent') THEN 'agent'
        WHEN key = 'LaomedoLocalSkill' THEN 'skill'
        WHEN key IN ('LaomedoGitHubIssue','LaomedoGitHubPR') THEN 'github'
        WHEN key IN ('TextInput','TextOutput') THEN 'text'
        WHEN key IN ('ChatInput','ChatOutput') THEN 'chat'
    END AS family
    FROM json_each(?)
),
nodes AS MATERIALIZED (
    SELECT g.id AS flow_id, n.value ->> '$.id' AS node_id,
           n.value ->> '$.data.type' AS kind,
           n.value -> '$.data.node' AS component, n.value AS node
    FROM graphs g, json_each(g.graph, '$.nodes') n
    WHERE n.type = 'object'
),
node_values AS MATERIALIZED (
    SELECT n.*, d.definition, d.family,
           n.component -> '$.template' AS template,
           n.node -> '$.data.laomedo_authoring_bindings' AS binding,
           n.component ->> '$.template.github_connection.value' AS connection,
           n.component ->> '$.template.repository_url.value' AS repository,
           substr(n.component ->> '$.template.repository_url.value', 20) AS repo_path
    FROM nodes n LEFT JOIN definitions d USING (kind)
),
component_documents AS (
    SELECT flow_id, node_id, kind, family, 0 AS installed, component AS document FROM node_values
    UNION ALL
    SELECT flow_id, node_id, kind, family, 1, definition FROM node_values
),
-- Remove only the fields validated below. Compare remaining typed leaves and
-- containers independently of JSON whitespace and object key ordering.
fixed_components AS MATERIALIZED (
    SELECT flow_id, node_id, installed, CASE family
        WHEN 'github' THEN json_remove(
            document, '$.template.github_connection.value', '$.template.repository_url.value',
            '$.template.labels.value', '$.template.labels.options', '$.template.state.value',
            '$.template.issue_choice.value', '$.template.issue_choice.options',
            '$.template.pr_choice.value', '$.template.pr_choice.options',
            '$.template.pr_choice.options_metadata', '$.template.discovery_status.value'
        )
        WHEN 'agent' THEN json_remove(
            document, '$.template.provider_connection.value', '$.template.provider_connection.show',
            '$.template.provider_connection.advanced', '$.template.provider_connection.options',
            '$.template.provider_connection.options_metadata',
            '$.template.runner_url.show', '$.template.bridge_url.show',
            '$.template.model.value', '$.template.model.options', '$.template.model.options_metadata',
            '$.template.effort.value', '$.template.effort.options',
            '$.template.operation.value', '$.template.task.value',
            '$.template.timeout_seconds.value', '$.template.run_timeout_seconds.value'
        )
        WHEN 'skill' THEN json_remove(document, '$.template.skill_id.value', '$.template.revision_id.value')
        WHEN 'text' THEN json_remove(document, '$.template.input_value.value')
        WHEN 'chat' THEN CASE kind WHEN 'ChatInput' THEN json_remove(document, '$.template.input_value.value')
            ELSE document END
    END AS document
    FROM component_documents
),
invalid_nodes AS (
    SELECT n.flow_id
    FROM node_values n
    WHERE n.family IS NULL
       OR ((n.family = 'text' OR n.kind = 'ChatInput') AND json_type(n.template, '$.input_value.value') IS NOT 'text')
       OR json_type(n.node, '$.id') IS NOT 'text'
       OR length(n.node_id) NOT BETWEEN 1 AND 256
       OR n.node_id GLOB '*[^a-zA-Z0-9_-]*'
       OR n.node ->> '$.type' IS NOT 'genericNode'
       OR n.node ->> '$.data.id' IS NOT n.node_id
       OR json_type(n.node, '$.position') IS NOT 'object'
       OR COALESCE(json_type(n.node, '$.position.x'), '') NOT IN ('integer', 'real')
       OR COALESCE(json_type(n.node, '$.position.y'), '') NOT IN ('integer', 'real')
       OR (SELECT count(*) FROM json_each(n.node, '$.position')) <> 2
       OR EXISTS (
           SELECT 1 FROM json_each(n.node)
           WHERE key NOT IN ('id','type','position','data','selected','dragging','measured',
                             'positionAbsolute','width','height')
              OR (key IN ('selected','dragging') AND type NOT IN ('true','false'))
              OR (key IN ('width','height') AND type NOT IN ('integer','real'))
              OR (key IN ('measured','positionAbsolute') AND (
                  type <> 'object' OR EXISTS (
                      SELECT 1 FROM json_each(CASE WHEN type = 'object' THEN value ELSE '{}' END) p
                      WHERE p.type NOT IN ('integer','real')
                         OR (key = 'measured' AND p.key NOT IN ('width','height'))
                         OR (key = 'positionAbsolute' AND p.key NOT IN ('x','y'))
                  )
              ))
       )
       OR EXISTS (
           SELECT 1 FROM json_each(n.node, '$.data')
           WHERE key NOT IN (
                  'id','type','node','description','display_name','selected_output','laomedo_authoring_bindings'
              )
              OR (key IN ('description','display_name') AND type <> 'text')
              OR (key = 'selected_output' AND NOT EXISTS (
                  SELECT 1 FROM json_each(n.definition, '$.outputs') o
                  WHERE o.value ->> '$.name' = json_each.value
              ))
       )
       OR EXISTS (
           SELECT 1 FROM fixed_components a JOIN fixed_components b USING (flow_id,node_id)
           WHERE a.flow_id = n.flow_id AND a.node_id = n.node_id AND a.installed <> b.installed
             AND EXISTS (
                 SELECT fullkey, type, atom FROM json_tree(a.document)
                 EXCEPT
                 SELECT fullkey, type, atom FROM json_tree(b.document)
             )
       )
),
invalid_github AS (
    SELECT n.flow_id FROM node_values n
    WHERE n.family = 'github' AND (
          json_type(n.template, '$.github_connection.value') IS NOT 'text'
       OR (n.connection NOT IN ('','host') AND (
           length(n.connection) <> 36 OR length(replace(n.connection, '-', '')) <> 32
           OR replace(n.connection, '-', '') GLOB '*[^0-9a-fA-F]*'
           OR substr(n.connection,9,1) <> '-' OR substr(n.connection,14,1) <> '-'
           OR substr(n.connection,19,1) <> '-' OR substr(n.connection,24,1) <> '-'
       ))
       OR json_type(n.component, '$.template.repository_url.value') IS NOT 'text'
       OR (n.repository <> '' AND (
           lower(substr(n.repository,1,19)) <> 'https://github.com/'
           OR n.repo_path GLOB '*[^a-zA-Z0-9_./-]*'
           OR rtrim(n.repo_path, '/') NOT GLOB '*?/?*'
           OR length(rtrim(n.repo_path, '/')) - length(replace(rtrim(n.repo_path, '/'), '/', '')) <> 1
           OR length(n.repo_path) - length(rtrim(n.repo_path, '/')) > 1
           OR substr(n.repo_path,1,1) = '/'
           OR substr(n.repo_path,1,instr(n.repo_path,'/')-1) IN ('.','..')
           OR substr(rtrim(n.repo_path,'/'),instr(n.repo_path,'/')+1) IN ('.','..')
       ))
       OR COALESCE(n.component ->> '$.template.state.value','') NOT IN ('open','closed','merged','all')
       OR (n.kind = 'LaomedoGitHubIssue' AND n.component ->> '$.template.state.value' = 'merged')
       OR json_type(n.component, '$.template.labels.value') IS NOT 'array'
       OR json_type(n.component, '$.template.labels.options') IS NOT 'array'
       OR json_type(n.component, '$.template.discovery_status.value') IS NOT 'text'
       OR EXISTS (
           SELECT 1 FROM json_each(n.component, '$.template.labels.value') WHERE type <> 'text'
           UNION ALL
           SELECT 1 FROM json_each(n.component, '$.template.labels.options') WHERE type <> 'text'
       )
       OR (n.kind = 'LaomedoGitHubIssue' AND (
           json_type(n.component, '$.template.issue_choice.value') IS NOT 'text'
           OR json_type(n.component, '$.template.issue_choice.options') IS NOT 'array'
       ))
       OR (n.kind = 'LaomedoGitHubPR' AND (
           json_type(n.component, '$.template.pr_choice.value') IS NOT 'text'
           OR json_type(n.component, '$.template.pr_choice.options') IS NOT 'array'
       ))
       OR EXISTS (
           SELECT 1 FROM json_each(n.component, '$.template.issue_choice.options') WHERE type <> 'text'
           UNION ALL
           SELECT 1 FROM json_each(n.component, '$.template.pr_choice.options') WHERE type <> 'text'
       )
       OR (
           json_type(n.component, '$.template.pr_choice.options_metadata') IS NOT NULL
           AND json_type(n.component, '$.template.pr_choice.options_metadata') NOT IN ('null','array')
       )
       OR EXISTS (
           SELECT 1 FROM json_each(n.component, '$.template.pr_choice.options_metadata') m
           WHERE json_type(n.component, '$.template.pr_choice.options_metadata') = 'array'
             AND (m.type <> 'object' OR CASE WHEN m.type = 'object' THEN (
                 (SELECT count(*) FROM json_each(m.value)) <> 4
                 OR json_type(m.value, '$.id') IS NOT 'text'
                 OR COALESCE(m.value ->> '$.state','') NOT IN ('open','closed','merged')
                 OR json_type(m.value, '$.laomedo_pr_search') IS NOT 'true'
                 OR json_type(m.value, '$.labels') IS NOT 'array'
                 OR EXISTS (SELECT 1 FROM json_each(m.value,'$.labels') WHERE type <> 'text')
             ) ELSE 0 END)
       )
    )
),
-- Provider selections and generated picker IDs are references, never tokens.
provider_ids AS (
    SELECT flow_id, template ->> '$.provider_connection.value' AS value
    FROM node_values WHERE family = 'agent'
    UNION ALL
    SELECT n.flow_id, p.atom
    FROM node_values n, json_each(n.template, '$.provider_connection.options') p
    WHERE n.family = 'agent'
    UNION ALL
    SELECT n.flow_id, CASE WHEN p.type = 'object' THEN p.value ->> '$.id' END
    FROM node_values n, json_each(n.template, '$.provider_connection.options_metadata') p
    WHERE n.family = 'agent' AND p.type <> 'null'
    UNION ALL
    SELECT flow_id, binding ->> '$.connection_id'
    FROM node_values WHERE family = 'agent' AND json_type(binding, '$.connection_id') = 'text'
),
invalid_provider_ids AS (
    SELECT flow_id FROM provider_ids
    WHERE value IS NULL OR (value <> '' AND (
        length(value) <> 36 OR length(replace(value, '-', '')) <> 32
        OR replace(value, '-', '') GLOB '*[^0-9a-fA-F]*'
        OR substr(value,9,1) <> '-' OR substr(value,14,1) <> '-'
        OR substr(value,19,1) <> '-' OR substr(value,24,1) <> '-'
    ))
),
invalid_agents AS (
    SELECT n.flow_id FROM node_values n
    WHERE n.family = 'agent' AND (
          json_type(n.template, '$.provider_connection.value') IS NOT 'text'
       OR json_type(n.template, '$.task.value') IS NOT 'text'
       OR length(CAST(n.template ->> '$.task.value' AS BLOB)) > 1048576
       OR json_type(n.template, '$.model.value') IS NOT 'text'
       OR json_type(n.template, '$.effort.value') IS NOT 'text'
       OR COALESCE(n.template ->> '$.operation.value','') NOT IN ('fresh','start')
       OR json_type(n.template, '$.timeout_seconds.value') IS NOT 'integer'
       OR (n.template ->> '$.timeout_seconds.value') NOT BETWEEN 1 AND 86400
       OR (n.kind = 'LaomedoClaudeAgent' AND (
           json_type(n.template, '$.run_timeout_seconds.value') IS NOT 'integer'
           OR (n.template ->> '$.run_timeout_seconds.value') NOT BETWEEN 1 AND 86400
       ))
       OR EXISTS (
           SELECT 1 FROM json_each(n.template) f
           WHERE f.key IN ('provider_connection','model','effort','runner_url','bridge_url')
             AND CASE WHEN f.type = 'object' THEN (
                 (f.key IN ('model','effort') AND (
                     length(f.value ->> '$.value') > 256 OR f.value ->> '$.value' GLOB '*[^a-zA-Z0-9_./:-]*'
                     OR EXISTS (
                         SELECT 1 FROM json_each(f.value,'$.options') o
                         WHERE o.type <> 'text' OR length(o.atom) > 256 OR o.atom GLOB '*[^a-zA-Z0-9_./:-]*'
                     )
                 ))
                 OR COALESCE(json_type(f.value,'$.options'),'array') <> 'array'
                 OR COALESCE(json_type(f.value,'$.options_metadata'),'array') <> 'array'
                 OR COALESCE(json_type(f.value,'$.show'),'false') NOT IN ('true','false')
                 OR COALESCE(json_type(f.value,'$.advanced'),'false') NOT IN ('true','false')
             ) ELSE 1 END
       )
       OR EXISTS (
           SELECT 1 FROM json_each(n.template,'$.provider_connection.options') p
           WHERE p.type <> 'text' OR p.atom = ''
       )
       OR EXISTS (
           SELECT 1 FROM json_each(n.template,'$.provider_connection.options_metadata') p
           WHERE CASE WHEN p.type = 'object' THEN
               (SELECT count(*) FROM json_each(p.value)) <> 3
               OR json_type(p.value,'$.id') IS NOT 'text' OR p.value ->> '$.id' = ''
               OR json_type(p.value,'$.display_name') IS NOT 'text'
               OR json_type(p.value,'$.laomedo_connection') IS NOT 'true'
           ELSE 1 END
       )
       OR EXISTS (
           SELECT 1 FROM json_each(n.template,'$.model.options_metadata') m
           WHERE CASE WHEN m.type = 'object' THEN
               EXISTS (
                   SELECT 1 FROM json_each(m.value)
                   WHERE key NOT IN ('id','display_name','resolved_model','laomedo_native_model')
                      OR (key = 'laomedo_native_model' AND type <> 'true')
                      OR (key <> 'laomedo_native_model' AND type <> 'text')
                      OR (key IN ('id','resolved_model') AND (
                          length(atom) NOT BETWEEN 1 AND 256
                          OR atom GLOB '*[^a-zA-Z0-9_./:-]*'
                      ))
               )
           ELSE 1 END
       )
    )
),
invalid_skills AS (
    SELECT n.flow_id FROM node_values n
    WHERE n.family = 'skill' AND (
          json_type(n.template, '$.skill_id.value') IS NOT 'text'
       OR json_type(n.template, '$.revision_id.value') IS NOT 'text'
       OR ((n.template ->> '$.skill_id.value' = '') <> (n.template ->> '$.revision_id.value' = ''))
       OR (n.template ->> '$.skill_id.value' <> '' AND (
           length(n.template ->> '$.skill_id.value') > 64
           OR n.template ->> '$.skill_id.value' NOT GLOB '[a-z0-9]*'
           OR n.template ->> '$.skill_id.value' GLOB '*[^a-z0-9_-]*'
           OR length(n.template ->> '$.revision_id.value') <> 71
           OR substr(n.template ->> '$.revision_id.value',1,7) <> 'sha256:'
           OR substr(n.template ->> '$.revision_id.value',8) GLOB '*[^a-f0-9]*'
       ))
    )
),
invalid_bindings AS (
    SELECT n.flow_id FROM node_values n
    WHERE n.binding IS NOT NULL AND json_type(n.binding) IS NOT 'null' AND (
          n.family NOT IN ('agent','skill') OR json_type(n.binding) IS NOT 'object'
       OR EXISTS (
           SELECT 1 FROM json_each(n.binding)
           WHERE key NOT IN ('connection_id','generation','resources')
       )
       OR COALESCE(json_type(n.binding,'$.connection_id'),'null') NOT IN ('text','null')
       OR COALESCE(json_type(n.binding,'$.generation'),'null') NOT IN ('integer','null')
       OR COALESCE(json_type(n.binding,'$.resources'),'array') <> 'array'
       OR (n.binding ->> '$.connection_id' IS NULL AND n.binding ->> '$.generation' IS NOT NULL)
       OR (n.binding ->> '$.connection_id' IS NOT NULL AND (
           n.family <> 'agent' OR n.binding ->> '$.connection_id' = ''
           OR COALESCE(n.binding ->> '$.generation',0) < 1
           OR (n.template ->> '$.provider_connection.value' <> ''
               AND lower(n.template ->> '$.provider_connection.value') <> lower(n.binding ->> '$.connection_id'))
       ))
       OR COALESCE(json_array_length(n.binding,'$.resources'),0) > CASE WHEN n.family = 'skill' THEN 1 ELSE 0 END
       OR EXISTS (
           SELECT 1 FROM json_each(n.binding,'$.resources') r
           WHERE CASE WHEN r.type = 'object' THEN (
               (SELECT count(*) FROM json_each(r.value)) <> 3
               OR r.value ->> '$.kind' IS NOT 'skill'
               OR r.value ->> '$.id' IS NOT n.template ->> '$.skill_id.value'
               OR r.value ->> '$.version' IS NOT n.template ->> '$.revision_id.value'
               OR n.template ->> '$.skill_id.value' = ''
           ) ELSE 1 END
       )
    )
),
edges AS MATERIALIZED (
    SELECT g.id AS flow_id, e.value AS edge,
           e.value -> '$.data.sourceHandle' AS outgoing,
           e.value -> '$.data.targetHandle' AS incoming
    FROM graphs g, json_each(g.graph, '$.edges') e
    WHERE e.type = 'object'
),
invalid_edges AS (
    SELECT e.flow_id
    FROM edges e
    LEFT JOIN node_values s ON s.flow_id = e.flow_id AND s.node_id = e.edge ->> '$.source'
    LEFT JOIN node_values t ON t.flow_id = e.flow_id AND t.node_id = e.edge ->> '$.target'
    WHERE s.node_id IS NULL OR t.node_id IS NULL
       OR json_type(e.edge, '$.id') IS NOT 'text' OR length(e.edge ->> '$.id') = 0
       OR json_type(e.outgoing) IS NOT 'object' OR json_type(e.incoming) IS NOT 'object'
       OR e.outgoing ->> '$.id' IS NOT s.node_id OR e.incoming ->> '$.id' IS NOT t.node_id
       OR e.outgoing ->> '$.dataType' IS NOT s.kind
       OR NOT EXISTS (
           SELECT 1 FROM json_each(s.component, '$.outputs') o
           WHERE o.value ->> '$.name' = e.outgoing ->> '$.name'
       )
       OR CASE
           WHEN s.family = 'skill' THEN NOT (
               t.family = 'agent'
               AND e.outgoing ->> '$.name' IS 'skill'
               AND e.incoming ->> '$.fieldName' IS 'skill_reference'
           )
           WHEN t.family = 'agent' THEN NOT (
               e.incoming ->> '$.fieldName' IS 'task' OR (
                   t.kind = 'LaomedoClaudeAgent' AND s.family = 'agent'
                   AND e.outgoing ->> '$.name' IS 'run'
                   AND e.incoming ->> '$.fieldName' IS 'verified_changes'
               )
           )
           WHEN t.kind = 'LaomedoGitHubIssue' THEN
               COALESCE(e.incoming ->> '$.fieldName','') NOT IN ('issue_reference','operation')
           WHEN t.kind = 'LaomedoGitHubPR' THEN e.incoming ->> '$.fieldName' IS NOT 'pr_context'
           WHEN t.kind = 'TextOutput' THEN e.incoming ->> '$.fieldName' IS NOT 'input_value'
           WHEN t.kind = 'ChatOutput' THEN NOT (
               s.kind = 'ChatInput' AND e.outgoing ->> '$.name' IS 'message'
               AND e.outgoing -> '$.output_types' IS json_array('Message')
               AND e.incoming ->> '$.fieldName' IS 'input_value'
               AND e.incoming -> '$.inputTypes' IS t.template -> '$.input_value.input_types'
               AND e.incoming ->> '$.type' IS t.template ->> '$.input_value.type'
           )
           ELSE 1
       END
       OR EXISTS (
           SELECT 1 FROM json_each(e.edge)
           WHERE key NOT IN ('id','source','target','sourceHandle','targetHandle','data',
                             'selected','animated','type')
              OR (key IN ('selected','animated') AND type NOT IN ('true','false'))
              OR (key = 'type' AND type <> 'text')
       )
       OR (SELECT count(*) FROM json_each(e.edge, '$.data')) <> 2
       OR EXISTS (
           SELECT 1 FROM json_tree(e.outgoing)
           WHERE (typeof(key) = 'text' AND key NOT IN ('id','name','dataType','output_types'))
              OR (key = 'output_types' AND type <> 'array')
              OR (key IN ('id','name','dataType') AND type <> 'text')
              OR (typeof(key) = 'integer' AND (type <> 'text' OR atom NOT IN ('JSON','Data','Message')))
       )
       OR EXISTS (
           SELECT 1 FROM json_tree(e.incoming)
           WHERE (typeof(key) = 'text' AND key NOT IN ('id','fieldName','type','inputTypes'))
              OR (key = 'inputTypes' AND type <> 'array')
              OR (key IN ('id','fieldName','type') AND type <> 'text')
              OR (typeof(key) = 'integer' AND (
                  type <> 'text' OR (t.kind <> 'ChatOutput' AND atom NOT IN ('JSON','Data','Message'))
              ))
       )
       -- The stored handle strings are consumed by the renderer as well.
       OR CASE WHEN NOT json_valid(e.edge ->> '$.sourceHandle') THEN 1
               WHEN json(e.edge ->> '$.sourceHandle') IS NOT json(e.outgoing) THEN 1 ELSE 0 END
       OR CASE WHEN NOT json_valid(e.edge ->> '$.targetHandle') THEN 1
               WHEN json(e.edge ->> '$.targetHandle') IS NOT json(e.incoming) THEN 1 ELSE 0 END
)
SELECT count(*) FROM graphs g
WHERE json_type(g.graph) <> 'null' AND (
    json_type(g.graph) <> 'object'
    -- Some SQLite builds truncate decoded text at NUL. Refuse that escape before
    -- relying on comparisons of decoded node IDs, settings, or component code.
    OR instr(g.graph, '\u0000') > 0
    OR json_type(g.graph, '$.nodes') IS NOT 'array'
    OR json_type(g.graph, '$.edges') IS NOT 'array'
    OR EXISTS (SELECT 1 FROM json_each(g.graph) WHERE key NOT IN ('nodes','edges','viewport'))
    OR (
        json_type(g.graph, '$.viewport') IS NOT NULL AND (
            json_type(g.graph, '$.viewport') <> 'object'
            OR (SELECT count(*) FROM json_each(g.graph, '$.viewport')) <> 3
            OR EXISTS (
                SELECT 1 FROM json_each(g.graph, '$.viewport')
                WHERE key NOT IN ('x','y','zoom') OR type NOT IN ('integer','real')
            )
        )
    )
    OR EXISTS (
        SELECT 1 FROM json_tree(g.graph) WHERE parent IS NOT NULL
        GROUP BY parent, key HAVING count(*) > 1
    )
    OR EXISTS (SELECT 1 FROM json_each(g.graph, '$.nodes') WHERE type <> 'object')
    OR EXISTS (SELECT 1 FROM json_each(g.graph, '$.edges') WHERE type <> 'object')
    OR EXISTS (SELECT 1 FROM nodes n WHERE n.flow_id = g.id GROUP BY n.node_id HAVING count(*) > 1)
    OR EXISTS (SELECT 1 FROM edges e WHERE e.flow_id = g.id GROUP BY e.edge ->> '$.id' HAVING count(*) > 1)
    OR EXISTS (SELECT 1 FROM invalid_nodes n WHERE n.flow_id = g.id)
    OR EXISTS (SELECT 1 FROM invalid_github n WHERE n.flow_id = g.id)
    OR EXISTS (SELECT 1 FROM invalid_provider_ids n WHERE n.flow_id = g.id)
    OR EXISTS (SELECT 1 FROM invalid_agents n WHERE n.flow_id = g.id)
    OR EXISTS (SELECT 1 FROM invalid_skills n WHERE n.flow_id = g.id)
    OR EXISTS (SELECT 1 FROM invalid_bindings n WHERE n.flow_id = g.id)
    OR EXISTS (SELECT 1 FROM invalid_edges e WHERE e.flow_id = g.id)
)

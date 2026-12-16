"""Recognize the persisted native event sequence for a two-node text run."""


class NativeTextEvents:
    """Provide bounded event predicates for SQLite history admission."""

    @classmethod
    def shape(cls, source_kind: str, sink_kind: str) -> str:
        """Require every event to match the job, canonical graph and stored builds."""
        source = cls._build_event(
            "source", "TextInput", "Text Input", "json_array(sink.id)", "false"
        )
        sink = cls._build_event(
            "sink", "TextOutput", "Text Output", "json_array()", "true"
        )
        graph = "CASE WHEN json_valid(flow.data) THEN flow.data ELSE 'null' END"
        metadata = "CASE WHEN json_valid(job.job_metadata) THEN job.job_metadata ELSE 'null' END"
        result = "CASE WHEN json_valid(job.result) THEN job.result ELSE 'null' END"
        return f"""
            json_type({{field}}) = 'object'
            AND (SELECT count(*) FROM json_each({{field}})) = 2
            AND json_type({{field}}, '$.event') = 'text'
            AND json_extract({{field}}, '$.event') = job_events.event_type
            AND json_type({{field}}, '$.data') = 'object'
            AND (SELECT count(*) FROM job_events AS related WHERE related.job_id = job_events.job_id) = 6
            AND EXISTS (
                SELECT 1 FROM job JOIN flow ON flow.id = job.flow_id AND flow.user_id = job.user_id
                JOIN vertex_build AS source ON source.job_id = job.job_id AND source.flow_id = flow.id
                JOIN vertex_build AS sink ON sink.job_id = job.job_id AND sink.flow_id = flow.id
                WHERE job.job_id = job_events.job_id AND job.status = 'completed' AND job.type = 'workflow'
                AND job.finished_timestamp IS NOT NULL AND source.valid = 1 AND sink.valid = 1
                AND ({source_kind}) = 'TextInput' AND ({sink_kind}) = 'TextOutput'
                AND (SELECT count(*) FROM vertex_build AS related WHERE related.job_id = job.job_id) = 2
                AND json_array_length({graph}, '$.nodes') = 2
                AND json_array_length({graph}, '$.edges') = 1
                AND json_extract({graph}, '$.edges[0].source') = source.id
                AND json_extract({graph}, '$.edges[0].target') = sink.id
                AND json_type({metadata}, '$.request.expose_graph_state') = 'true'
                AND json_extract({metadata}, '$.request.stream_protocol') = 'langflow'
                AND CASE job_events.seq
                    WHEN 1 THEN job_events.event_type = 'vertices_sorted'
                        AND (SELECT count(*) FROM json_each({{field}}, '$.data')) = 2
                        AND json_extract({{field}}, '$.data.ids') = json_array(source.id)
                        AND json_extract({{field}}, '$.data.to_run') IN
                            (json_array(source.id, sink.id), json_array(sink.id, source.id))
                    WHEN 2 THEN job_events.event_type = 'build_start'
                        AND json_extract({{field}}, '$.data') = json_object()
                    WHEN 3 THEN {source}
                    WHEN 4 THEN {sink}
                    WHEN 5 THEN job_events.event_type = 'output'
                        AND json_array_length({result}, '$.outputs') = 1
                        AND json_extract({{field}}, '$.data.component_id') = sink.id
                        AND json_extract({{field}}, '$.data') = json_extract({result}, '$.outputs[0]')
                    WHEN 6 THEN job_events.event_type = 'end'
                        AND (SELECT count(*) FROM json_each({{field}}, '$.data')) = 1
                        AND json_type({{field}}, '$.data.build_duration') IN ('real','integer')
                        AND json_extract({{field}}, '$.data.build_duration') BETWEEN 0 AND 1.7976931348623157e308
                    ELSE 0 END
            )
        """

    @staticmethod
    def _build_event(row, kind, display, next_vertices, terminal):
        data = f"CASE WHEN json_valid({row}.data) THEN json({row}.data) ELSE NULL END"
        timestamp = "json_extract({field}, '$.data.build_data.timestamp')"
        return f"""
            job_events.event_type = 'end_vertex'
            AND (SELECT count(*) FROM json_each({{field}}, '$.data')) = 2
            AND json_extract({{field}}, '$.data.output_meta') = json_object(
                'component_id', {row}.id, 'display_name', '{display}', 'vertex_type', '{kind}',
                'is_output', json('{terminal}'), 'is_terminal', json('{terminal}'),
                'output_types', json_array('Message')
            )
            AND json_type({{field}}, '$.data.build_data') = 'object'
            AND (SELECT count(*) FROM json_each({{field}}, '$.data.build_data')) = 8
            AND json_extract({{field}}, '$.data.build_data.id') = {row}.id
            AND json_type({{field}}, '$.data.build_data.valid') = 'true'
            AND json_type({{field}}, '$.data.build_data.params') = 'text'
            AND json_extract({{field}}, '$.data.build_data.params') = {row}.params
            AND json_type({{field}}, '$.data.build_data.data') = 'object'
            AND json_extract({{field}}, '$.data.build_data.data') = ({data})
            AND json_extract({{field}}, '$.data.build_data.inactivated_vertices') = json_array()
            AND json_extract({{field}}, '$.data.build_data.next_vertices_ids') = {next_vertices}
            AND json_extract({{field}}, '$.data.build_data.top_level_vertices') = {next_vertices}
            AND json_type({{field}}, '$.data.build_data.timestamp') = 'text'
            AND length({timestamp}) IN (20,27) AND substr({timestamp},11,1) = 'T'
            AND substr({timestamp},-1) = 'Z' AND julianday({timestamp}) IS NOT NULL
        """

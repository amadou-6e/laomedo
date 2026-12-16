"""Recognize the persisted native event sequence for a two-node text or chat run."""


class NativeTextEvents:
    """Provide bounded event predicates for SQLite history admission."""

    @classmethod
    def shape(
        cls, source_kind: str, sink_kind: str, *, run_id: str, thread_id: str
    ) -> str:
        """Require every event to match the job, canonical graph and stored builds."""
        chat = f"({source_kind}) = 'ChatInput'"
        graph = "CASE WHEN json_valid(flow.data) THEN flow.data ELSE 'null' END"
        metadata = "CASE WHEN json_valid(job.job_metadata) THEN job.job_metadata ELSE 'null' END"
        result = "CASE WHEN json_valid(job.result) THEN job.result ELSE 'null' END"
        langflow = cls._langflow_sequence(chat, result)
        agui = cls._agui_sequence(chat, run_id, thread_id, result)
        return f"""
            json_type({{field}}) = 'object'
            AND EXISTS (
                SELECT 1 FROM job JOIN flow ON flow.id = job.flow_id AND flow.user_id = job.user_id
                JOIN background_build_evidence AS source ON source.job_id = job.job_id AND source.flow_id = flow.id
                JOIN background_build_evidence AS sink ON sink.job_id = job.job_id AND sink.flow_id = flow.id
                WHERE job.job_id = job_events.job_id AND job.status = 'completed' AND job.type = 'workflow'
                AND job.finished_timestamp IS NOT NULL AND source.valid = 1 AND sink.valid = 1
                AND (({source_kind}) = 'TextInput' AND ({sink_kind}) = 'TextOutput'
                     OR {chat} AND ({sink_kind}) = 'ChatOutput'
                                AND json_type({metadata}, '$.request.persist_messages') = 'true')
                AND (SELECT count(*) FROM background_build_evidence AS related WHERE related.job_id = job.job_id) = 2
                AND json_array_length({graph}, '$.nodes') = 2
                AND json_array_length({graph}, '$.edges') = 1
                AND json_extract({graph}, '$.edges[0].source') = source.id
                AND json_extract({graph}, '$.edges[0].target') = sink.id
                AND json_type({metadata}, '$.request.expose_graph_state') = 'true'
                AND CASE json_extract({metadata}, '$.request.stream_protocol')
                    WHEN 'langflow' THEN ({langflow})
                    WHEN 'agui' THEN ({agui})
                    ELSE 0 END
            )
        """

    @classmethod
    def _langflow_sequence(cls, chat, result):
        """Check the native pass-through text or chat frames."""
        source = cls._build_event(
            "source", "TextInput", "Text Input", "json_array(sink.id)", "false"
        )
        sink = cls._build_event(
            "sink", "TextOutput", "Text Output", "json_array()", "true"
        )
        chat_source = cls._build_event(
            "source", "ChatInput", "Chat Input", "json_array(sink.id)", "false"
        )
        chat_sink = cls._build_event(
            "sink", "ChatOutput", "Chat Output", "json_array()", "true"
        )
        source_message = cls._message_event("source")
        sink_message = cls._message_event("sink")
        output_event = f"""
            job_events.event_type = 'output'
            AND json_array_length({result}, '$.outputs') = 1
            AND json_extract({{field}}, '$.data.component_id') = sink.id
            AND json_extract({{field}}, '$.data') = json_extract({result}, '$.outputs[0]')
        """
        end_event = """
            job_events.event_type = 'end'
            AND (SELECT count(*) FROM json_each({field}, '$.data')) = 1
            AND json_type({field}, '$.data.build_duration') IN ('real','integer')
            AND json_extract({field}, '$.data.build_duration') BETWEEN 0 AND 1.7976931348623157e308
        """
        return f"""
            (SELECT count(*) FROM json_each({{field}})) = 2
            AND json_type({{field}}, '$.event') = 'text'
            AND json_extract({{field}}, '$.event') = job_events.event_type
            AND json_type({{field}}, '$.data') = 'object'
            AND (SELECT count(*) FROM job_events AS related WHERE related.job_id = job_events.job_id)
                = CASE WHEN {chat} THEN 8 ELSE 6 END
                AND CASE job_events.seq
                    WHEN 1 THEN job_events.event_type = 'vertices_sorted'
                        AND (SELECT count(*) FROM json_each({{field}}, '$.data')) = 2
                        AND json_extract({{field}}, '$.data.ids') = json_array(source.id)
                        AND json_extract({{field}}, '$.data.to_run') IN
                            (json_array(source.id, sink.id), json_array(sink.id, source.id))
                    WHEN 2 THEN job_events.event_type = 'build_start'
                        AND json_extract({{field}}, '$.data') = json_object()
                    WHEN 3 THEN CASE WHEN {chat} THEN ({source_message}) ELSE ({source}) END
                    WHEN 4 THEN CASE WHEN {chat} THEN ({chat_source}) ELSE ({sink}) END
                    WHEN 5 THEN CASE WHEN {chat} THEN ({sink_message}) ELSE ({output_event}) END
                    WHEN 6 THEN CASE WHEN {chat} THEN ({chat_sink}) ELSE ({end_event}) END
                    WHEN 7 THEN {chat} AND ({output_event})
                    WHEN 8 THEN {chat} AND ({end_event})
                    ELSE 0 END
        """

    @classmethod
    def _agui_sequence(cls, chat, run_id, thread_id, result):
        """Match the default two-node AG-UI frames to retained native data."""
        payload = "json({field})"
        pending = "json_object('status', 'pending', 'output', NULL)"
        sink_data = "CASE WHEN json_valid(sink.data) THEN sink.data ELSE NULL END"
        sink_message = f"json_extract({sink_data}, '$.results.message.data.id')"
        source_message = cls._agui_message("source")
        output_message = cls._agui_message("sink")
        source_step = (
            f"{payload} = json_object('type', 'STEP_FINISHED', 'stepName', source.id)"
        )
        sink_step = (
            f"{payload} = json_object('type', 'STEP_FINISHED', 'stepName', sink.id)"
        )
        source_delta = cls._agui_delta("source")
        sink_delta = cls._agui_delta("sink")
        finished = f"{payload} = json_object('type', 'RUN_FINISHED', 'threadId', ({thread_id}), 'runId', ({run_id}))"
        end_event = """
            job_events.event_type = 'CUSTOM'
            AND (SELECT count(*) FROM json_each({field})) = 3
            AND json_extract({field}, '$.name') = 'langflow.event'
            AND json_type({field}, '$.value') = 'object'
            AND (SELECT count(*) FROM json_each({field}, '$.value')) = 2
            AND json_extract({field}, '$.value.event_type') = 'end'
            AND json_type({field}, '$.value.data') = 'object'
            AND (SELECT count(*) FROM json_each({field}, '$.value.data')) = 1
            AND json_type({field}, '$.value.data.build_duration') IN ('real','integer')
            AND json_extract({field}, '$.value.data.build_duration') BETWEEN 0 AND 1.7976931348623157e308
        """
        return f"""
            json_type({{field}}, '$.type') = 'text'
            AND json_extract({{field}}, '$.type') = job_events.event_type
            AND ({run_id}) IS NOT NULL AND ({thread_id}) IS NOT NULL
            AND (SELECT count(*) FROM job_events AS related WHERE related.job_id = job_events.job_id)
                = CASE WHEN {chat} THEN 13 ELSE 9 END
            AND json_array_length({result}, '$.outputs') = 1
            AND json_extract({result}, '$.outputs[0].component_id') = sink.id
            AND json_extract({result}, '$.outputs[0].metadata.component_type')
                = CASE WHEN {chat} THEN 'ChatOutput' ELSE 'TextOutput' END
            AND json_extract({result}, '$.outputs[0].content')
                = json_extract({sink_data}, CASE WHEN {chat} THEN '$.results.message.text' ELSE '$.results.text.text' END)
            AND CASE job_events.seq
                WHEN 1 THEN {payload} = json_object('type', 'RUN_STARTED', 'threadId', ({thread_id}), 'runId', ({run_id}))
                WHEN 2 THEN {payload} = json_object('type', 'STATE_SNAPSHOT', 'snapshot', json_object('nodes', json_object()))
                WHEN 3 THEN job_events.event_type = 'STATE_SNAPSHOT'
                    AND (SELECT count(*) FROM json_each({{field}})) = 2
                    AND (SELECT count(*) FROM json_each({{field}}, '$.snapshot')) = 1
                    AND json_extract({{field}}, '$.snapshot.nodes') IN (
                        json_object(source.id, {pending}, sink.id, {pending}),
                        json_object(sink.id, {pending}, source.id, {pending})
                    )
                WHEN 4 THEN CASE WHEN {chat} THEN ({source_message}) ELSE ({source_step}) END
                WHEN 5 THEN CASE WHEN {chat} THEN ({source_step}) ELSE ({source_delta}) END
                WHEN 6 THEN CASE WHEN {chat} THEN ({source_delta}) ELSE ({sink_step}) END
                WHEN 7 THEN CASE WHEN {chat} THEN ({output_message}) ELSE ({sink_delta}) END
                WHEN 8 THEN CASE WHEN {chat} THEN
                    {payload} = json_object('type', 'TEXT_MESSAGE_START', 'messageId', {sink_message}, 'role', 'assistant')
                    ELSE ({end_event}) END
                WHEN 9 THEN CASE WHEN {chat} THEN
                    {payload} = json_object('type', 'TEXT_MESSAGE_END', 'messageId', {sink_message})
                    ELSE ({finished}) END
                WHEN 10 THEN {chat} AND ({sink_step})
                WHEN 11 THEN {chat} AND ({sink_delta})
                WHEN 12 THEN {chat} AND ({end_event})
                WHEN 13 THEN {chat} AND ({finished})
                ELSE 0 END
        """

    @staticmethod
    def _agui_delta(row):
        valid_data = f"CASE WHEN json_valid({row}.data) THEN {row}.data END"
        return f"""
            json({{field}}) = json_object('type', 'STATE_DELTA', 'delta', json_array(json_object(
                'op', 'add', 'path', '/nodes/' || {row}.id,
                'value', json_object('status', 'success', 'output', json({valid_data}))
            )))
        """

    @classmethod
    def _agui_message(cls, row):
        return f"""
            job_events.event_type = 'CUSTOM' AND (SELECT count(*) FROM json_each({{field}})) = 3
            AND json_extract({{field}}, '$.name') = 'langflow.event'
            AND json_type({{field}}, '$.value') = 'object'
            AND (SELECT count(*) FROM json_each({{field}}, '$.value')) = 2
            AND json_extract({{field}}, '$.value.event_type') = 'add_message'
            AND ({cls._message_value(row, '$.value.data')})
        """

    @classmethod
    def _message_event(cls, row):
        """The native add_message event adds the stored ID to the built Message."""
        return f"job_events.event_type = 'add_message' AND ({cls._message_value(row, '$.data')})"

    @staticmethod
    def _message_value(row, path):
        data = f"CASE WHEN json_valid({row}.data) THEN {row}.data ELSE NULL END"
        return f"""
            json_type({{field}}, '{path}') = 'object'
            AND json_type({{field}}, '{path}.id') = 'text'
            AND json_extract({{field}}, '{path}.id') = json_extract({data}, '$.results.message.data.id')
            AND json_remove({{field}} -> '{path}', '$.id') = json_extract({data}, '$.results.message')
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

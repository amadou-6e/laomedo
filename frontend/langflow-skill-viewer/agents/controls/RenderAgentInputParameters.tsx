import { Fragment, useMemo, useState } from "react";
import { getNodeInputColors } from "@/CustomNodes/helpers/get-node-input-colors";
import { getNodeInputColorsName } from "@/CustomNodes/helpers/get-node-input-colors-name";
import {
  isCanvasVisible,
  isInternalField,
} from "@/CustomNodes/helpers/parameter-filtering";
import { sortToolModeFields } from "@/CustomNodes/helpers/sort-tool-mode-field";
import getFieldTitle from "@/CustomNodes/utils/get-field-title";
import useFlowStore from "@/stores/flowStore";
import { scapedJSONStringfy } from "@/utils/reactflowUtils";
import NodeInputField from "../NodeInputField";
import { findPrimaryInput } from "./utils";
import AgentAdvancedControls, { advancedAgentFields, isAgentControlHidden } from "./AgentAdvancedControls";
import { advancedSkillFields, isConnectedSkillSetting, isGitHubSkillNode, isSkillControlHidden, isSkillNode, skillFieldInfo, skillSourceError, SKILL_SOURCE_ERROR_CODE } from "./SkillNodeControls";
import { isPRNode, isIssueNode, isGitHubControlHidden, isVisiblePRState, prFieldRank, prFeedback, PR_DISCOVERY_ERROR_CODE } from "./PRNodeControls";
import NodeErrorNotice from "@/components/laomedoErrors/NodeErrorNotice";
import PrivateSkillControls, { SkillSourceSuggestions } from "@/modals/skillFilesModal/private/PrivateSkillControls";
import GitHubAccountControls from "@/modals/github/interface/GitHubAccountControls";
import { savedGitHubAccount } from "@/modals/github/selection";

const RenderInputParameters = ({
  data,
  types,
  isToolMode,
  showNode,
  shownOutputs,
  showHiddenOutputs,
}) => {
  const edges = useFlowStore((state) => state.edges);
  const [nativeSource, setNativeSource] = useState(false);
  const feedback = prFeedback(data);
  const githubKind = isPRNode(data) ? "pr" : isIssueNode(data) ? "issue" : undefined;

  const templateFields = useMemo(() => {
    return Object.keys(data.node?.template || {})
      .filter((templateField) => !isInternalField(templateField) && !isAgentControlHidden(data, templateField, edges) && !isSkillControlHidden(data, templateField) && !isGitHubControlHidden(data, templateField))
      .sort((a, b) =>
        prFieldRank(data, a) - prFieldRank(data, b) || sortToolModeFields(
          a,
          b,
          data.node!.template,
          data.node?.field_order ?? [],
          isToolMode,
        ),
      );
  }, [data, data.node?.template, data.node?.field_order, isToolMode, edges]);

  const advancedFields = useMemo(() => isSkillNode(data)
    ? advancedSkillFields(data, templateFields, edges, isToolMode)
    : advancedAgentFields(data, templateFields, edges, isToolMode),
    [data, templateFields, edges, isToolMode]);
  const shownTemplateFields = useMemo(() => {
    return templateFields.filter((templateField) => {
      const template = data.node?.template[templateField];
      return !advancedFields.includes(templateField) && (isVisiblePRState(data, templateField, isToolMode) || isCanvasVisible(template, isToolMode) ||
        (template?.show && isConnectedSkillSetting(data, templateField, edges)));
    });
  }, [templateFields, data, isToolMode, advancedFields, edges]);

  const memoizedColors = useMemo(() => {
    const colorMap = new Map();

    templateFields.forEach((templateField) => {
      const template = data.node?.template[templateField];
      if (template) {
        colorMap.set(templateField, {
          colors: getNodeInputColors(
            template.input_types,
            template.type,
            types,
          ),
          colorsName: getNodeInputColorsName(
            template.input_types,
            template.type,
            types,
          ),
        });
      }
    });

    return colorMap;
  }, [templateFields, types, data.node?.template]);

  const memoizedKeys = useMemo(() => {
    const keyMap = new Map();

    templateFields.forEach((templateField) => {
      const template = data.node?.template[templateField];
      if (template) {
        keyMap.set(
          templateField,
          scapedJSONStringfy({
            inputTypes: template.input_types,
            type: template.type,
            id: data.id,
            fieldName: templateField,
            proxy: template.proxy,
          }),
        );
      }
    });

    return keyMap;
  }, [templateFields, data.id, data.node?.template]);

  const { displayHandleMap, primaryInputFieldName } = useMemo(() => {
    return findPrimaryInput(
      shownTemplateFields,
      data.node?.template ?? {},
      isToolMode,
      data.id,
      edges,
    );
  }, [shownTemplateFields, data.node?.template, isToolMode, data.id, edges]);

  // LE-1810 (T8): a minimized node still shows ALL its input handles —
  // each one gets a distinct vertical offset on the collapsed card.
  const handleFields = useMemo(
    () =>
      shownTemplateFields.filter(
        (templateField) => displayHandleMap.get(templateField) ?? false,
      ),
    [shownTemplateFields, displayHandleMap],
  );

  const renderInputParameters = (fields: string[], advanced = false) => fields.map(
    (templateField: string, idx: number) => {
      const template = data.node?.template[templateField];

      const memoizedColor = memoizedColors.get(templateField);
      const memoizedKey = memoizedKeys.get(templateField);
      const handleIdx = handleFields.indexOf(templateField);

      return (
        <Fragment key={memoizedKey}>
        {showNode && githubKind && templateField === "repository_url" && <GitHubAccountControls data={data} kind={githubKind} mode="account" />}
        {showNode && githubKind === "issue" && templateField === "labels" && savedGitHubAccount(data.node?.template?.github_connection?.value) ? <GitHubAccountControls data={data} kind="issue" mode="labels" /> : showNode && githubKind && templateField === (githubKind === "pr" ? "pr_choice" : "issue_choice") && savedGitHubAccount(data.node?.template?.github_connection?.value) ? <GitHubAccountControls data={data} kind={githubKind} mode="selector" /> : showNode && ((isSkillNode(data) && templateField === "source") || (githubKind && templateField === "repository_url")) && !(displayHandleMap.get(templateField) ?? false) && !template.load_from_db && !nativeSource ? <SkillSourceSuggestions data={data} fieldName={templateField} onUseVariable={() => setNativeSource(true)} /> : <NodeInputField
          lastInput={
            !(shownOutputs.length > 0 || showHiddenOutputs || (!advanced && advancedFields.length > 0)) &&
            idx === fields.length - 1
          }
          key={memoizedKey}
          data={data}
          colors={memoizedColor.colors}
          title={isSkillNode(data) && templateField === "source" ? "Source or Repository" : getFieldTitle(data.node?.template!, templateField)}
          info={skillFieldInfo(data, templateField)}
          name={templateField}
          tooltipTitle={template.input_types?.join("\n") ?? template.type}
          required={template.required}
          id={{
            inputTypes: template.input_types,
            type: template.type,
            id: data.id,
            fieldName: templateField,
          }}
          type={template.type}
          optionalHandle={template.input_types}
          proxy={template.proxy}
          showNode={showNode}
          colorName={memoizedColor.colorsName}
          isToolMode={isToolMode && template.tool_mode}
          isPrimaryInput={templateField === primaryInputFieldName}
          displayHandle={!advanced && (displayHandleMap.get(templateField) ?? false)}
          minimizedHandleTop={
            handleIdx === -1
              ? undefined
              : `${(((handleIdx + 1) / (handleFields.length + 1)) * 100).toFixed(2)}%`
          }
        />}
        {showNode && isSkillNode(data) && templateField === "source" && nativeSource && !template.load_from_db && <button type="button" className="nodrag nopan px-5 text-xs text-muted-foreground underline" onClick={() => setNativeSource(false)}>Browse sources</button>}
        {showNode && templateField === "source" && skillSourceError(data) && (
          <div role="alert" data-testid="skill-source-error" className="px-5 pb-2 text-sm text-destructive">
            <NodeErrorNotice message={SKILL_SOURCE_ERROR_CODE} label={skillSourceError(data)}
              context={{ nodeId: data.id, nodeType: data.type }} />
          </div>
        )}
        {showNode && templateField === "repository_url" && feedback && (
          <div role={feedback.error ? "alert" : "status"} data-testid="pr-source-feedback"
            className={`px-5 pb-2 text-sm ${feedback.error ? "text-destructive" : "text-muted-foreground"}`}>
            {feedback.error ? <NodeErrorNotice message={PR_DISCOVERY_ERROR_CODE} label={feedback.message}
              context={{ nodeId: data.id, nodeType: "LaomedoGitHubPR" }} /> : feedback.message}
          </div>
        )}
        </Fragment>
      );
    },
  );

  // LE-1810 (B05 polish): with several handles on a collapsed card the
  // percentage offsets land too close together — an invisible spacer grows
  // the card so each handle gets breathing room (~18px per handle).
  const minimizedSpacer =
    !showNode && handleFields.length > 1 ? (
      <div
        aria-hidden="true"
        data-testid="minimized-handle-spacer"
        style={{ height: `${(handleFields.length + 1) * 18}px` }}
      />
    ) : null;

  return (
    <>
      {minimizedSpacer}
      {renderInputParameters(shownTemplateFields)}
      {advancedFields.length > 0 && <AgentAdvancedControls nodeId={data.id} visible={showNode}
        label={isSkillNode(data) ? "Advanced settings" : "Advanced controls"}>
        {isGitHubSkillNode(data) && <PrivateSkillControls data={data} />}
        {renderInputParameters(advancedFields, true)}
      </AgentAdvancedControls>}
    </>
  );
};

export default RenderInputParameters;

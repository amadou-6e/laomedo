import { useCallback, useEffect, useRef, useState } from "react";
import { ChevronDown, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import useFlowStore from "@/stores/flowStore";
import useAuthStore from "@/stores/authStore";
import { connectionRequest } from "@/components/laomedoGitHubConnections/api";
import type { ConnectionIndex } from "@/components/laomedoGitHubConnections/types";
import { filterPRChoices } from "@/CustomNodes/GenericNode/components/RenderInputParameters/PRNodeControls";
import { subscribePrivateInvalidation } from "@/modals/skillFilesModal/private/api";
import type { GitHubNodeKind, GitHubTargetChoice } from "../models";
import { nodeConnectionCapabilities, privateNodeRequest } from "./api";
import { savedGitHubAccount } from "../selection";

/** Shared saved-account controls. These reads never authorize modifications. */
export default function GitHubAccountControls({ data, kind, mode }: {
  data: any; kind: GitHubNodeKind; mode: "account" | "selector" | "labels";
}) {
  const [enabled, setEnabled] = useState(false);
  const [host, setHost] = useState(false);
  const [index, setIndex] = useState<ConnectionIndex>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [targets, setTargets] = useState<GitHubTargetChoice[]>([]);
  const [availableLabels, setAvailableLabels] = useState<string[]>([]);
  const [search, setSearch] = useState("");
  const [expanded, setExpanded] = useState(false);
  const [activeOption, setActiveOption] = useState(-1);
  const [refresh, setRefresh] = useState(0);
  const epoch = useRef(0);
  const pending = useRef<AbortController>();
  const setNode = useFlowStore(state => state.setNode);
  const profile = useAuthStore(state => state.userData?.id);
  const template = data.node?.template;
  const field = kind === "pr" ? "pr_choice" : "issue_choice";
  const account = String(template?.github_connection?.value || "");
  const privateAccount = savedGitHubAccount(account);
  const repository = String(template?.repository_url?.value || "");
  const choice = String(template?.[field]?.value || "");
  const labels = kind === "pr" ? "[]" : JSON.stringify(template?.labels?.value || []);
  const state = kind === "pr" ? "all" : String(template?.state?.value || "open");
  const queryLabels = mode === "labels" ? "[]" : labels;
  const queryState = mode === "labels" ? "all" : state;
  const selectedLabels: string[] = JSON.parse(labels);
  const label = kind === "pr" ? "Pull request" : "Issue";
  const noun = kind === "pr" ? "pull requests" : "issues";
  const discoveryNoun = mode === "labels" ? "labels" : noun;
  const listId = `github-targets-${data.id}`;

  const update = useCallback((fields: Record<string, unknown>, clearOptions = false) => {
    setNode(data.id, (old: any) => {
      const next = { ...old.data.node.template };
      for (const [name, value] of Object.entries(fields)) next[name] = { ...next[name], value };
      if (clearOptions) next[field] = { ...next[field], options: [], options_metadata: [] };
      if (clearOptions || "repository_url" in fields) next.labels = { ...next.labels, options: [], options_metadata: [] };
      return { ...old, data: { ...old.data, node: { ...old.data.node, template: next } } };
    });
  }, [data.id, field, setNode]);

  const clear = useCallback(() => {
    ++epoch.current;
    pending.current?.abort();
    setIndex(undefined); setTargets([]); setAvailableLabels([]); setSearch(""); setExpanded(false);
    setActiveOption(-1); setBusy(false);
  }, []);

  useEffect(() => {
    let active = true;
    nodeConnectionCapabilities(kind).then(value => { if (active) { setEnabled(value.enabled); setHost(value.host); } });
    return () => { active = false; clear(); };
  }, [clear, kind]);

  useEffect(() => subscribePrivateInvalidation(() => {
    clear();
    if (privateAccount) {
      update({}, true);
      setError("Account access changed. Refresh to check access.");
    }
  }), [privateAccount, clear, update]);

  useEffect(() => {
    clear(); setError("");
    if (!enabled || (mode !== "account" && (!privateAccount || !repository))) return;
    const current = epoch.current;
    const controller = new AbortController(); pending.current = controller;
    const active = () => epoch.current === current && !controller.signal.aborted;
    setBusy(true);
    // Old native options may contain titles: retain only the numeric selection.
    const number = choice.match(/^#([1-9][0-9]*)(?: |$)/)?.[1];
    if (mode === "selector") update({ [field]: number ? `#${number}` : "" }, true);
    if (mode === "labels") update({}, true);
    (async () => {
      try {
        const result = await connectionRequest();
        if (!active()) return;
        setIndex(result.index);
        if (mode === "account") return;
        const selected = result.index.connections.find(entry => entry.connection.id === account);
        if (selected && selected.connection.state !== "ready") throw Error("Sign in again to use this account.");
        const name = repository.match(/^https:\/\/github\.com\/([A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+?)\/?$/)?.[1]?.replace(/\.git$/i, "");
        const repo = selected?.connection.repositories.find(entry => entry.full_name.toLowerCase() === name?.toLowerCase());
        if (!repo) {
          update({ [field]: "" }, true);
          throw Error("Repository not available to this account.");
        }
        const response = await privateNodeRequest("discover", {
          connection_id: account, repository_url: `https://github.com/${repo.full_name}`,
          kind, labels: JSON.parse(queryLabels), state: queryState as "open" | "closed" | "all",
        }, controller.signal);
        if (!active()) return;
        if (mode === "labels") {
          if (!Array.isArray(response.labels) || response.labels.some(item => typeof item !== "string")) throw Error("Invalid response");
          setAvailableLabels([...new Set<string>(response.labels)]);
          return;
        }
        const items: GitHubTargetChoice[] = kind === "pr" ? response.prs : response.issues;
        if (!Array.isArray(items) || items.some(item => !/^#[1-9][0-9]* .+/.test(item.choice))) throw Error("Invalid response");
        setTargets(items);
        update({ [field]: number && items.some(item => item.choice.startsWith(`#${number} `)) ? `#${number}` : "" }, true);
      } catch (failure) {
        if (!active()) return;
        setTargets([]); setAvailableLabels([]);
        if (mode !== "account") update({}, true);
        const message = failure instanceof Error ? failure.message : "";
        const safe = ["Repository not available to this account.", "Account session unavailable", "Account or repository access unavailable", "GitHub could not confirm repository access. Review this account in Settings.", "Sign in again to use this account."];
        setError(safe.includes(message) ? message : mode === "account" ? "Unable to load connections. Refresh to try again." : `Unable to load ${discoveryNoun}. Refresh to try again.`);
      } finally { if (active()) setBusy(false); }
    })();
    return () => { ++epoch.current; controller.abort(); };
    // A target choice is not a new discovery request; filters and identity are.
  }, [enabled, account, privateAccount, repository, queryLabels, queryState, mode, kind, profile, refresh, clear, field, discoveryNoun, update]);

  if (!template?.github_connection || (!enabled && !account)) return null;
  const selected = index?.connections.find(entry => entry.connection.id === account);
  const matches = kind === "pr" ? filterPRChoices(search, targets.map(item => item.choice), targets.map(item => ({ id: item.choice, state: item.state, labels: item.labels, laomedo_pr_search: true })))
    : targets.filter(item => search.toLowerCase().split(/\s+/).every(term => item.choice.toLowerCase().includes(term))).map(item => item.choice);
  const choose = (value: string) => {
    update({ [field]: value.match(/^#[1-9][0-9]*/)?.[0] || "" });
    setExpanded(false); setSearch(""); setActiveOption(-1);
  };
  return <section className="nodrag nopan grid gap-2 px-5 py-3 text-sm" aria-label={mode === "labels" ? "Issue labels" : `${label} connection`}>
    {mode === "account" && <>
      <label htmlFor={`github-account-${data.id}`}>Connection</label>
      <select id={`github-account-${data.id}`} value={account} disabled={!enabled || busy}
        className="w-full rounded border bg-background p-2 text-foreground" onChange={event => {
          clear(); setError("");
          update({ github_connection: event.target.value, repository_url: "", [field]: "", labels: [], discovery_status: "" }, true);
        }}>
        <option value="" disabled>Choose a connection</option>
        <option value="host" disabled={!host}>Configured host connection{host ? "" : " — Not configured"}</option>
        {privateAccount && !selected && <option value={account} disabled>Connection unavailable</option>}
        {index?.connections.map(({ connection, availability }) => <option key={connection.id} value={connection.id} disabled={(availability || connection.state) !== "ready"}>
          @{connection.principal.login}{(availability || connection.state) === "ready" ? " — Connected" : " — Reconnect required"}
        </option>)}
      </select>
    </>}
    {mode === "labels" && privateAccount && <>
      <label id={`github-labels-${data.id}`}>Labels</label>
      <Popover open={expanded} onOpenChange={open => { setExpanded(open); if (!open) setSearch(""); }}>
        <PopoverTrigger asChild><Button type="button" variant="outline" ignoreTitleCase
          aria-labelledby={`github-labels-${data.id}`} disabled={!repository || busy || Boolean(error)} className="w-full justify-between">
          <span className="truncate">{selectedLabels.length ? selectedLabels.join(", ") : "Select labels"}</span><ChevronDown className="h-4 w-4 shrink-0" />
        </Button></PopoverTrigger>
        <PopoverContent align="start" className="nodrag nopan max-h-48 overflow-auto p-2" aria-label="Available labels">
          <input type="search" aria-label="Search labels" placeholder="Search labels" value={search} onChange={event => setSearch(event.target.value)}
            className="mb-1 w-full rounded border bg-background p-2 text-sm" />
          {[...new Set([...availableLabels, ...selectedLabels])].filter(item => item.toLowerCase().includes(search.toLowerCase())).map(item => <label key={item} className="flex cursor-pointer items-center gap-2 rounded p-2 hover:bg-muted">
            <Checkbox checked={selectedLabels.includes(item)} onCheckedChange={checked => update({
              labels: checked === true ? [...selectedLabels, item] : selectedLabels.filter(value => value !== item), [field]: "",
            }, true)} />{item}
          </label>)}
          {!availableLabels.length && !selectedLabels.length && <p className="p-2 text-muted-foreground">No labels available.</p>}
        </PopoverContent>
      </Popover>
    </>}
    {mode === "selector" && privateAccount && <>
      <label htmlFor={`github-search-${data.id}`}>{label}</label>
      <div onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) { setExpanded(false); setActiveOption(-1); } }}>
        <input id={`github-search-${data.id}`} role="combobox" aria-autocomplete="list" aria-expanded={expanded}
          aria-controls={listId} aria-activedescendant={activeOption >= 0 ? `${listId}-${activeOption}` : undefined}
          disabled={!repository || busy || Boolean(error)}
          value={expanded ? search : (targets.find(item => item.choice.startsWith(`${choice} `))?.choice || "")}
          onFocus={() => { setSearch(""); setExpanded(true); }}
          onChange={event => { setSearch(event.target.value); setActiveOption(-1); setExpanded(true); }}
          onKeyDown={event => {
            if (event.key === "Escape") { event.stopPropagation(); setExpanded(false); setActiveOption(-1); }
            else if (event.key === "ArrowDown" && matches.length) { event.preventDefault(); setExpanded(true); setActiveOption(value => Math.min(value + 1, matches.length - 1)); }
            else if (event.key === "ArrowUp" && matches.length) { event.preventDefault(); setActiveOption(value => Math.max(0, value - 1)); }
            else if (event.key === "Enter" && expanded && matches[activeOption]) { event.preventDefault(); choose(matches[activeOption]); }
          }}
          placeholder={!repository ? "Choose a repository" : kind === "pr" ? "Search PRs, state:open, label:bug" : "Search issues"}
          className="w-full rounded border bg-background p-2 disabled:opacity-50" />
        {expanded && <div id={listId} role="listbox" aria-label={label} className="mt-1 max-h-48 overflow-auto rounded border bg-background shadow-lg">
          {matches.map((item, index) => <button key={item} id={`${listId}-${index}`} type="button" role="option"
            aria-selected={item.startsWith(`${choice} `)} onMouseDown={event => event.preventDefault()} onClick={() => choose(item)}
            className={`block w-full px-2 py-1 text-left hover:bg-muted ${activeOption === index ? "bg-muted" : ""}`}>{item}</button>)}
          {!matches.length && <p className="p-2 text-muted-foreground">No matching {noun}.</p>}
        </div>}
      </div>
    </>}
    {busy && <p role="status" className="text-muted-foreground">{mode === "account" ? "Loading connections…" : `Loading ${discoveryNoun}…`}</p>}
    {error && <p role="alert" className="text-destructive">{error}</p>}
    <div className="flex items-center justify-between gap-2 text-xs">
      {privateAccount && <a href="/settings/github" className="underline">Review GitHub access</a>}
      <button type="button" disabled={busy || !enabled} className="ml-auto flex items-center gap-1 rounded px-1 py-1 hover:bg-muted"
        onClick={() => setRefresh(value => value + 1)} aria-label={`Refresh ${mode === "account" ? "connections" : discoveryNoun}`}><RefreshCw className="h-3 w-3" />Refresh</button>
    </div>
  </section>;
}

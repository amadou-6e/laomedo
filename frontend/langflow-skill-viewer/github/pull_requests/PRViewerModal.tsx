import GitHubInspectionError, { describeGitHubInspectionFailure } from "../interface/InspectionError";
import { describeNodeFailure, type NodeFailure } from "@/components/laomedoErrors/nodeErrors";
import { useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import { api } from "@/controllers/API/api";
import { getBaseUrl } from "@/customization/utils/urls";
import BaseModal from "@/modals/baseModal";
import type { NodeTemplate as Template } from "../models";
import type { Snapshot } from "./models";
import { prSelection, safeLink } from "./selection";
import { connectionRequest } from "@/components/laomedoGitHubConnections/api";
import { privateNodeRequest } from "../interface/api";
import { subscribePrivateInvalidation } from "@/modals/skillFilesModal/private/api";

export default function PRViewerModal({ template, open, setOpen }: { template: Template; open: boolean; setOpen: (open:boolean)=>void }) {
  const selection = prSelection(template);const key=JSON.stringify(selection);
  const [snapshot,setSnapshot]=useState<Snapshot|null>(null);const [loading,setLoading]=useState(false);const [error,setError]=useState<NodeFailure|null>(null);const [reload,setReload]=useState(0);
  useEffect(() => subscribePrivateInvalidation(() => { if (selection.account) { setSnapshot(null); setReload(value => value + 1); } }), [selection.account]);
  useEffect(()=>{
    const controller=new AbortController();setSnapshot(null);setError(null);setLoading(false);
    if(!open)return()=>controller.abort();
    if(!selection.url){setError(describeNodeFailure("selected_pr_required", undefined));return()=>controller.abort();}
    setLoading(true);
    const read = async () => {
      if (!selection.account) return (await api.post<Snapshot>(`${getBaseUrl()}laomedo/github-prs/inspect`,{repository_url:selection.repository_url,pr_number:selection.pr_number,labels:selection.labels,state:selection.state},{signal:controller.signal})).data;
      const index = (await connectionRequest()).index;
      const account = index.connections.find(entry => entry.connection.id === selection.account && entry.connection.state === "ready");
      const name = selection.repository_url.slice("https://github.com/".length).replace(/\/$/, "").replace(/\.git$/i, "");
      const repository = account?.connection.repositories.find(entry => entry.full_name.toLowerCase() === name.toLowerCase());
      if (!repository) throw Error("Account repository unavailable");
      const result = await privateNodeRequest("inspect", {
        connection_id: selection.account, repository_url: `https://github.com/${repository.full_name}`,
        kind: "pr", labels: [], state: "all", number: selection.pr_number,
      }, controller.signal);
      return { schema_version: "laomedo.pr-inspection.v1", pr: result.pr, fetched_at: result.fetched_at } as Snapshot;
    };
    read().then((data)=>{
      if(controller.signal.aborted)return;
      if(data.schema_version!=="laomedo.pr-inspection.v1" || data.pr.number!==selection.pr_number || data.pr.url.toLowerCase()!==selection.url.toLowerCase())throw Error("identity mismatch");
      setSnapshot(data);
    }).catch((failure)=>{if(!controller.signal.aborted)setError(describeGitHubInspectionFailure(failure,"pr"));}).finally(()=>{if(!controller.signal.aborted)setLoading(false);});
    return()=>controller.abort();
  },[open,key,reload]);
  return <BaseModal open={open} setOpen={setOpen} size="large">
    <BaseModal.Header description="Read the selected live PR. This does not run an agent or change GitHub."><span>PR viewer</span></BaseModal.Header>
    <BaseModal.Content>
      <nav className="mb-3 flex gap-3" aria-label="PR views">
        <button type="button" aria-current="page" className="rounded border px-3 py-2">PR viewer</button>
        {selection.url ? <a href={selection.url} target="_blank" rel="noopener noreferrer" className="rounded border px-3 py-2" data-testid="pr-open-browser">Open in GitHub</a> : <span aria-disabled="true" className="px-3 py-2">Open in GitHub</span>}
      </nav>
      {loading && <p role="status">Loading current PR...</p>}
      {error && <GitHubInspectionError failure={error} />}
      {snapshot && <article data-testid="pr-viewer-content" className="break-words">
        <h2 className="mb-3 text-xl font-semibold">#{snapshot.pr.number} {snapshot.pr.title}</h2>
        <p className="mb-2">State: {snapshot.pr.state} | Labels: {snapshot.pr.labels.join(", ") || "None"}</p>
        <p className="mb-2">{snapshot.pr.head.branch} → {snapshot.pr.base} | Draft: {snapshot.pr.draft ? "Yes" : "No"} | Merged: {snapshot.pr.merged ? "Yes" : "No"}</p><p className="mb-4 text-sm text-muted-foreground">Updated: {snapshot.pr.updated_at} | Read: {snapshot.fetched_at}</p>
        <ReactMarkdown skipHtml components={{img:()=> <span>[Image omitted]</span>,a:({href,children})=>safeLink(href) ? <a href={safeLink(href)} target="_blank" rel="noopener noreferrer" className="underline">{children}</a> : <span>{children}</span>}}>{snapshot.pr.body}</ReactMarkdown>
      </article>}
      <button type="button" disabled={loading || !selection.url} className="mt-4 rounded border px-3 py-2" onClick={()=>setReload(reload+1)}>Refresh PR</button>
    </BaseModal.Content>
  </BaseModal>;
}

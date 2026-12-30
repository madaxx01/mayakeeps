import { useState } from "react";
import { createRoot } from "react-dom/client";
import { Connections, request } from "./Connections";
import { Boxes, Brain, ChartNoAxesColumn, Cpu, Mic, Palette, Plug } from "lucide-react";

const tabs = [
  ["providers", "AI providers", Plug], ["models", "Models", Cpu], ["voice", "Voice", Mic],
  ["integrations", "Integrations", Boxes], ["privacy", "Memory & privacy", Brain],
  ["appearance", "Appearance", Palette], ["usage", "Usage", ChartNoAxesColumn]
] as const;

type ServerStatus = {
  server: {enabled: boolean; allow_writes: boolean};
  grants: Record<string, string[]>; snippets: Record<string, string>;
  audit_log: {server: string; ts: string; tool: string; ok: boolean}[];
};
const clients = {cursor:"Cursor", antigravity:"Google Antigravity", claude:"Claude Desktop", vscode:"VS Code"};
const permissions = {tasks:"Read tasks", memory:"Read memories and profile", journal:"Read recent journal", writes:"Add tasks and notes"};

function Integration({id, state, refresh}: {id: keyof typeof clients; state: ServerStatus; refresh: () => void}) {
  const previous = state.grants[id];
  const [scopes,setScopes] = useState(previous || ["tasks"]);
  const [feedback,setFeedback] = useState("");
  const [snippet,setSnippet] = useState("");
  const [busy,setBusy] = useState(false);
  async function update(revoke: boolean) {
    setBusy(true); setSnippet(""); setFeedback("");
    try {
      const {token} = await request("/api/mcp/grants/" + id, {scopes: revoke ? [] : scopes});
      if (!revoke) {
        const template = state.snippets[id === "vscode" ? "vscode_copilot" : "claude_desktop_and_cursor"];
        const config = template.replace("<PASTE_MAYAKEEPS_MCP_TOKEN>",token);
        try {await navigator.clipboard.writeText(config); setFeedback("Copied. Replace the previous configuration in " + clients[id] + ".");}
        catch {setSnippet(config); setFeedback("Copy the configuration below. It contains your private token.");}
      } else setFeedback("Access revoked.");
      refresh();
    } catch (e) {setFeedback(String(e));}
    finally {setBusy(false);}
  }
  const recent = state.audit_log.filter(row => row.server === id).slice(0,3);
  return <details className="setup-box">
    <summary><b>{clients[id]}</b> · {previous ? state.server.enabled ? "Access granted" : "Paused" : "Set up"}</summary>
    <p className="muted">Merge the copied {id === "vscode" ? "servers" : "mcpServers"} entry into {clients[id]}’s MCP configuration, then restart the client. The JSON includes a private token. Replacing it revokes the previous token.</p>
    <div className="row">{Object.entries(permissions).map(([key,label]) =>
      <label key={key}><input type="checkbox" checked={scopes.includes(key)}
        disabled={busy || (key === "writes" && !state.server.allow_writes)}
        onChange={e => setScopes(e.target.checked ? [...scopes,key] : scopes.filter(s => s !== key))}/>{label}</label>)}</div>
    <div className="row">
      <button disabled={busy || !scopes.length || !state.server.enabled} className="small primary"
        onClick={() => update(false)}>{previous ? "Replace and copy JSON" : "Grant and copy JSON"}</button>
      {previous && <button className="small danger" disabled={busy} onClick={() => update(true)}>Revoke</button>}
    </div>
    <div role="status" className="muted">{feedback}</div>
    {snippet && <textarea readOnly value={snippet} aria-label="Private MCP configuration" onFocus={e => e.target.select()}/>}
    {recent.map((r,i) => <div key={i} className="muted">{r.ts} · {r.tool} · {r.ok ? "Allowed" : "Denied"}</div>)}
  </details>;
}

let unmount = () => {};
export function mountSettings(active:string, choose:(key:string)=>void, refresh:()=>void) {
  unmount();
  const tabsRoot = createRoot(document.getElementById("settings-tabs")!);
  const providersRoot = createRoot(document.getElementById("connections")!);
  const appsRoot = createRoot(document.getElementById("integrations")!);
  unmount = () => {tabsRoot.unmount(); providersRoot.unmount(); appsRoot.unmount();};
  function renderTabs(key: string) {
    tabsRoot.render(tabs.map(([value,label,Icon]) =>
      <button key={value} aria-pressed={value === key} onClick={() => {
        choose(value); if (value !== "usage") renderTabs(value);
      }}><Icon size={16}/>{label}</button>));
  }
  renderTabs(active);
  providersRoot.render(<Connections onChange={refresh}/>);
  return (state:ServerStatus, reload:()=>void) => appsRoot.render(
    (Object.keys(clients) as (keyof typeof clients)[]).map(id =>
      <Integration id={id} key={id} state={state} refresh={reload}/>));
}

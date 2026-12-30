import { useEffect, useRef, useState } from "react";
import { CheckCircle2, ChevronDown, ExternalLink } from "lucide-react";

type Connection = {
  connected: boolean; source?: string; auth_mode?: string; email?: string;
  env_var?: string; key_available?: boolean; key_saved?: boolean;
  oauth_connected?: boolean; oauth_configured?: boolean; oauth_expired?: boolean;
  gcloud_available?: boolean; adc_available?: boolean; cli_available?: boolean;
  login?: { state: string; message: string }; manage_url?: string;
};
type Status = Connection & Record<string, Connection>;
const names = { chatgpt: "ChatGPT", openai: "OpenAI API", gemini: "Google Gemini", local: "Local server" };
type Provider = keyof typeof names;

export async function request(path: string, body?: object) {
  const token = localStorage.getItem("mayakeeps_token");
  const resp = await fetch(path, {
    method: body ? "POST" : "GET",
    headers: { "Content-Type": "application/json", ...(token ? {Authorization: "Bearer " + token} : {}) },
    body: body && JSON.stringify(body),
  });
  const data = await resp.json();
  if (!resp.ok) throw new Error(data.error || data.detail || "Request failed");
  return data;
}

function connection(status: Status, id: Provider): Connection {
  return id === "chatgpt" ? status : status[id] || {};
}

export function Connections({onChange}: {onChange: () => void}) {
  const [status, setStatus] = useState<Status>();
  const [error, setError] = useState("");
  useEffect(() => {
    request("/models/status").then(setStatus).catch(e => setError(e.message));
  }, []);
  if (!status) return <p role="status">{error || "Loading connections…"}</p>;
  return <div className="mk-connections">
    <style>{styles}</style>
    {(Object.keys(names) as Provider[]).map(id =>
      <ProviderCard key={id} id={id} info={connection(status, id)}
        refresh={async () => {setStatus(await request("/models/status")); onChange();}} />)}
  </div>;
}

function ProviderCard({id, info, refresh}: {id: Provider; info: Connection; refresh: () => Promise<void>}) {
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [advanced, setAdvanced] = useState(false);
  const [url, setUrl] = useState("");
  const [models, setModels] = useState<string[]>([]);
  const mounted = useRef(true);
  useEffect(() => {mounted.current = true; return () => {mounted.current = false;};}, []);
  const dual = id === "gemini";
  const path = "/models/" + id;
  const account = id === "gemini" ? "Google" : names[id];
  const summary = info.connected
    ? info.auth_mode === "api_key" || id === "openai" ? "API key · " + (info.env_var || "saved")
      : info.email || "Account connected"
    : info.oauth_expired ? "Reconnect account" : id === "local" ? "Ollama or compatible server" : "Set up";
  async function run(action: () => Promise<void>) {
    setBusy(true); setMessage(""); setModels([]);
    try { await action(); }
    catch (e) { setMessage(e instanceof Error ? e.message : "Connection failed."); }
    finally { setBusy(false); setUrl(""); }
  }
  async function login(source = "browser") {
    const start = await request(path + "/login?source=" + source, {});
    if (start.needs_oauth_config) { setAdvanced(true); setMessage(start.message); return; }
    if (!start.connected) {
      if (start.url) {
        setUrl(start.url);
        window.open(start.url, "_blank", "noopener,noreferrer");
      }
      setMessage(start.user_code ? "Enter code " + start.user_code + " in your browser." : "Finish signing in in your browser.");
      const until = Date.now() + 310000;
      while (mounted.current) {
        await new Promise(resolve => setTimeout(resolve, 1800));
        if (!mounted.current) return;
        const state = connection(await request("/models/status"), id).login;
        if (state && ["complete", "connected", "done"].includes(state.state)) break;
        if (!state || state.state !== "pending" || Date.now() > until)
          throw new Error(state?.message || "Sign-in timed out. Try again.");
      }
    }
    await refresh(); setMessage("Account connected."); setAdvanced(false);
  }
  function change(action: string, body = {}) {
    run(async () => {await request(path + "/" + action, body); await refresh(); setMessage("Connection updated.");});
  }
  const methods = [["oauth", "Account", info.oauth_connected, info.oauth_connected || info.oauth_expired],
                   ["api_key", "API key", info.key_available, info.key_saved]] as const;
  return <details className="mk-provider">
    <summary><strong>{names[id]}</strong><span>{info.connected && <CheckCircle2 size={14} />}{summary}</span><ChevronDown size={15}/></summary>
    <fieldset disabled={busy}>
      {dual && <small>API charges may apply. Account sign-in does not verify plan coverage.</small>}
      {id === "openai" && <small>Enables voice and image generation. Automatic memory search can send text to OpenAI for embeddings.</small>}
      {id === "local" && <small>Start your local server, test it here, then select its models under Models.</small>}
      {dual && methods.map(([mode, label, usable, removable]) => (usable || removable) &&
        <div key={mode}><b>{label}</b>
          {mode === info.auth_mode && info.connected ? "Selected for this provider" :
            usable ? <button onClick={() => change("credential/" + mode)}>Test and use</button> : "Expired"}
          {removable && <button onClick={() => change("credential/" + mode + "?remove=true")}>Remove {mode === "oauth" ? "account" : "saved key"}</button>}
        </div>)}
      <div>
        {id !== "openai" && id !== "local" && <button className="primary" onClick={() => run(() => login())}>
          {(dual ? info.oauth_connected : info.connected) ? "Reconnect " : "Sign in with "}{account}</button>}
        {(info.connected || id === "local") && <button onClick={() => run(async () => {
          const result = await request("/models/verify", {provider: id});
          if (!result.ok) throw new Error(result.error);
          setMessage("Model list accessible · " + result.model_count + " models");
          setModels(result.models.map((m: {id: string}) => m.id));
        })}>Test connection</button>}
        {!dual && info.connected && info.source !== "env" && <button onClick={() => change("disconnect")}>Disconnect</button>}
      </div>
      {id !== "chatgpt" && id !== "local" && !info.env_var &&
        <form onSubmit={e => {e.preventDefault(); const form = e.currentTarget;
          change("key", {api_key: new FormData(form).get("key")}); form.reset();}}>
          <input required name="key" type="password" autoComplete="off" aria-label={names[id]+" key"} placeholder="API key"/>
          <button>Save and use</button>
          {info.manage_url && <a target="_blank" rel="noreferrer" href={info.manage_url}>Get key <ExternalLink size={12}/></a>}
        </form>}
      {dual && <button aria-expanded={advanced} onClick={() => setAdvanced(!advanced)}>Advanced sign-in <ChevronDown size={13}/></button>}
      {advanced && <>
        <small>Use a registered desktop OAuth client. Sign-in uses a local browser callback.</small>
        <form onSubmit={e => {e.preventDefault(); const form = e.currentTarget;
          const data = new FormData(form);
          run(async () => {
            await request(path + "/oauth-config", {client_id: data.get("id"), client_secret: data.get("secret")});
            form.reset(); await login();
          });}}>
          <input required name="id" placeholder="Client ID" aria-label="Client ID"/>
          <input type="password" name="secret" autoComplete="off" placeholder="Client secret if needed" aria-label="Client secret"/>
          <button>Save and sign in</button>
        </form>
        {id === "gemini" && <div>
          {(info.adc_available || info.gcloud_available) && <button onClick={() => run(() => login("gcloud"))}>
            {info.adc_available ? "Use Google Cloud credentials" : "Sign in via gcloud"}</button>}
          {info.cli_available && <button onClick={() => run(() => login("cli"))}>Use current Gemini CLI session until expiry</button>}
        </div>}
      </>}
    </fieldset>
    {message && <p role="status">{message} {url && <a target="_blank" rel="noreferrer" href={url}>Open sign-in</a>}</p>}
    {!!models.length && <p style={{maxHeight:120, overflow:"auto"}}>{models.join(" · ")}</p>}
  </details>;
}

const styles = `
.mk-connections{display:grid;gap:9px;font-size:14px;min-width:0}
.mk-provider{border:1px solid var(--rule,#a1886844);border-radius:13px;background:var(--panel-2,#b3997610);overflow-wrap:anywhere}
.mk-provider summary{display:flex;align-items:center;gap:10px;cursor:pointer;padding:16px;list-style:none}
.mk-provider summary span{margin-left:auto;display:flex;align-items:center;gap:6px;font-size:12px;color:var(--ink-dim,var(--ink-soft))}
.mk-provider summary svg:first-child{color:var(--green,#58875a)}
.mk-provider[open] summary>svg{transform:rotate(180deg)}
.mk-provider fieldset{padding:0 16px 16px;border:0;display:grid;gap:10px;min-width:0;margin:0}
.mk-provider fieldset>div,.mk-provider form{display:flex;flex-wrap:wrap;align-items:center;gap:8px;font-size:12px}
.mk-provider input{flex:1;min-width:110px;width:140px;padding:9px;border-radius:8px;border:1px solid var(--rule-2,#a1886855)}
.mk-provider button{width:fit-content;cursor:pointer;font:inherit;font-size:12px;color:inherit;background:transparent;padding:7px 10px;border:1px solid var(--rule-2,#a1886866);border-radius:8px}
.mk-provider button:hover{border-color:currentColor}
.mk-provider button.primary{background:var(--accent,#a44930);color:var(--send-ink,#fff)}
.mk-provider p{font-size:13px;padding:0 16px 12px;margin:0}
.mk-provider small{line-height:1.6;font-size:13px}
.mk-provider a{color:inherit}
`;

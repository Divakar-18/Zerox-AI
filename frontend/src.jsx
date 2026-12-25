import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";

const confidenceLabels = {
  composite: "Overall",
  retrieval: "Retrieval",
  citation_coverage: "Citation coverage",
  completeness: "Completeness",
};
const exampleQuestion = "How soon after declaring a P1 must the first customer status update go out?";

async function request(path, token, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {
      ...(token ? { Authorization: "Bearer " + token } : {}),
      ...options.headers,
    },
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = body?.detail;
    throw new Error(typeof detail === "string" ? detail :
      Array.isArray(detail) ? detail.map(item => item.msg).join("; ") :
        "Request failed (HTTP " + response.status + ").");
  }
  return body;
}

function Ranking({ title, hits, hybrid, citations = [] }) {
  return <section className={hybrid ? "panel ranking hybrid" : "panel ranking dense"}>
    <div className="section-title"><h2>{title}</h2><small>{hits.length} {hits.length === 1 ? "chunk" : "chunks"}</small></div>
    <p className="muted">{hybrid ? "Dense + BM25 fusion, ranked by relevance" : "Chroma cosine similarity"}</p>
    {hits.length ? <ol>{hits.map((hit, index) => {
      const citation = citations.find(item => item.label === index + 1);
      return <li key={hit.chunk_id} id={hybrid ? "source-" + (index + 1) : undefined} tabIndex={hybrid ? -1 : undefined}>
        <div className="hit-title"><strong>{hit.source}</strong><span title={hybrid ? "Reranker relevance" : "Cosine similarity"}>{(hybrid ? hit.rerank_score : hit.score)?.toFixed(3)}</span></div>
        {(hit.section_heading || hit.page) && <div className="muted">
          {[hit.section_heading, hit.page && "Page " + hit.page].filter(Boolean).join(" · ")}
        </div>}
        <p>{hit.text}</p>
        {citation && <blockquote>{citation.quote}</blockquote>}
      </li>;
    })}</ol> : <p>No chunks retrieved.</p>}
  </section>;
}

function Result({ data }) {
  const { answer, hybrid, dense_only: dense } = data;
  const labels = new Set(answer.citations.map(item => item.label));
  return <>
    <section className="panel answer">
      <div className="section-title"><h2>Answer</h2><span className="status">
        {answer.status === "answered" ? "Answered" : "Insufficient evidence"}
      </span></div>
      <p className="response">{answer.answer.split(/(\[\d+\])/g).map((part, index) => {
        const label = Number(part.slice(1, -1));
        return labels.has(label) && /^\[\d+\]$/.test(part) ?
          <a className="citation" key={index} href={"#source-" + label} aria-label={"View citation " + label}>{part}</a> : part;
      })}</p>
      <div className="confidence">
        {Object.entries(confidenceLabels).map(([key, label]) => <div key={key}>
          <label htmlFor={"confidence-" + key}>{label} <strong>{Math.round(answer.confidence[key] * 100)}%</strong></label>
          <meter id={"confidence-" + key} min="0" max="1" value={answer.confidence[key]}></meter>
        </div>)}
      </div>
      {answer.missing.length > 0 && <p className="muted"><strong>Still unresolved</strong> {answer.missing.join(" · ")}</p>}
      {answer.citation_checks.some(item => !item.supported) && <details>
        <summary>Unsupported citation checks</summary>
        <ul>{answer.citation_checks.filter(item => !item.supported).map((item, index) =>
          <li key={index}>{item.claim} — [{item.label}] {item.reason}</li>)}</ul>
      </details>}
    </section>
    <div className="comparison">
      <Ranking title="Hybrid" hits={hybrid} hybrid citations={answer.citations}/>
      <Ranking title="Dense only" hits={dense}/>
    </div>
  </>;
}

function App() {
  const questionInput = useRef(null);
  const [documents, setDocuments] = useState([]);
  const [token, setToken] = useState("");
  const [question, setQuestion] = useState("");
  const [result, setResult] = useState(null);
  const [searching, setSearching] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [askError, setAskError] = useState("");
  const [corpusStatus, setCorpusStatus] = useState("");
  const [uploadResult, setUploadResult] = useState("");

  async function loadDocuments(accessToken) {
    try {
      setDocuments(await request("/v1/documents", accessToken));
      setCorpusStatus("");
    } catch (error) {
      setDocuments([]);
      setCorpusStatus(error.message);
    }
  }

  useEffect(() => { loadDocuments(""); }, []);

  async function ask(event) {
    event.preventDefault();
    if (searching || !question.trim()) return;
    setSearching(true);
    setResult(null);
    setAskError("");
    try {
      setResult(await request("/v1/ask/compare", token, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: question.trim() }),
      }));
    } catch (error) {
      setAskError(error.message);
    } finally {
      setSearching(false);
    }
  }

  async function ingest(event) {
    event.preventDefault();
    const form = event.currentTarget;
    setUploading(true);
    setCorpusStatus("");
    setUploadResult("");
    try {
      const indexed = await request("/v1/ingest", token, { method: "POST", body: new FormData(form) });
      form.reset();
      await loadDocuments(token);
      setUploadResult(`Indexed ${indexed.indexed_chunks} ${indexed.indexed_chunks === 1 ? "chunk" : "chunks"} from ${indexed.filename}.`);
    } catch (error) {
      setCorpusStatus(error.message);
    } finally {
      setUploading(false);
    }
  }

  return <>
    <header className="masthead"><div className="shell bar">
      <div className="brand"><span className="mark" aria-hidden="true">Z</span>Zerox</div>
      <a className="docs-link" href="/docs">API docs <span aria-hidden="true">↗</span></a>
    </div></header>
    <main className="shell">
      <div className="intro"><h1>Ask your documents.</h1>
        <p>Find an answer, then trace it back to the passage that supports it.</p></div>
      <div className="workspace">
        <div className="work">
          <form className="panel ask" onSubmit={ask} aria-busy={searching}>
            <label htmlFor="question">Question</label>
            <textarea id="question" ref={questionInput} value={question} onChange={event => setQuestion(event.target.value)}
              onKeyDown={event => {
                if ((event.ctrlKey || event.metaKey) && event.key === "Enter" && !event.nativeEvent.isComposing) {
                  event.preventDefault();
                  event.currentTarget.form.requestSubmit();
                }
              }}
              placeholder="What do you want to find in the corpus?" required maxLength={2000}/>
            <div className="composer-actions">
              {documents.some(doc => doc.filename === "incident-runbook.md") && <button type="button" className="sample" onClick={() => {
                setQuestion(exampleQuestion);
                questionInput.current.focus();
              }}>Try the P1 deadline question <span aria-hidden="true">↗</span></button>}
              <button className="primary" disabled={searching}>{searching ? "Searching…" : "Ask and compare"} <span aria-hidden="true">→</span></button>
            </div>
            {askError && <p role="alert" className="error">{askError}</p>}
          </form>
          {searching && <div className="pending" role="status"><span className="pulse" aria-hidden="true"/>Retrieving chunks and checking citations…</div>}
          {result && <Result data={result}/>}
        </div>
        <aside className="panel corpus">
          <div className="section-title"><h2>Corpus</h2><span className="status">{documents.length} documents</span></div>
          <ul className="documents">{documents.map(doc => <li key={doc.document_id}>
            <span>{doc.filename}</span><small>{doc.indexed_chunks} {doc.indexed_chunks === 1 ? "chunk" : "chunks"}</small>
          </li>)}</ul>
          <form className="upload" onSubmit={ingest} aria-busy={uploading}>
            <label htmlFor="file">Add a document</label>
            <input id="file" type="file" name="file" accept=".txt,.md,.markdown,.html,.htm,.pdf" required/>
            <button className="secondary" disabled={uploading}>{uploading ? "Indexing…" : "Ingest document"}</button>
          </form>
          {uploadResult && <p role="status" className="upload-result">{uploadResult}</p>}
          <details>
            <summary>API access token</summary>
            <form onSubmit={event => { event.preventDefault(); loadDocuments(token); }}>
              <label htmlFor="token">Bearer token</label>
              <input type="password" id="token" value={token} onChange={event => setToken(event.target.value)} autoComplete="off"/>
              <button className="secondary">Apply token</button>
            </form>
          </details>
          {corpusStatus && <p role="alert" className="error">{corpusStatus}</p>}
        </aside>
      </div>
    </main>
  </>;
}

createRoot(document.getElementById("root")).render(<App/>);

import { useState } from "react";
import { ExternalLink, GitBranch, RefreshCw, ShieldAlert } from "lucide-react";
import { fetchGitHubDiagnostics, resetGitHubBreaker } from "../engine/executor";
import type { GitHubDiagnosticReport } from "../engine/types";

export function GitHubDiagTab() {
  const [repo, setRepo] = useState("fastapi/fastapi");
  const [loading, setLoading] = useState(false);
  const [report, setReport] = useState<GitHubDiagnosticReport | null>(null);

  const handleRun = async () => {
    setLoading(true);
    try {
      const res = await fetchGitHubDiagnostics(repo);
      setReport(res);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="section-spacer">
      <div className="callout">
        <GitBranch size={15} style={{ flexShrink: 0, marginTop: 1 }} />
        <div>
          <strong>Live Public GitHub Repo Diagnostics</strong> — calls real <span className="mono">https://api.github.com/repos/&#123;owner&#125;/&#123;repo&#125;</span> + <span className="mono">/issues</span> in browser, runs triage scoring through our multi-agent classifier, and protects against HTTP 403/429 rate limits with a real <span className="mono">CircuitBreaker</span>.
        </div>
      </div>

      <div className="inline-flex" style={{ width: "100%", flexWrap: "wrap" }}>
        <input
          id="github-repo-slug"
          name="githubRepoSlug"
          className="input mono"
          style={{ flex: 1, minWidth: 220 }}
          value={repo}
          onChange={(e) => setRepo(e.target.value)}
          placeholder="owner/repo (e.g. fastapi/fastapi or temporalio/temporal)"
          aria-label="GitHub repository slug"
        />
        <button className="btn btn-primary" onClick={handleRun} disabled={loading}>
          <RefreshCw size={13} />
          {loading ? "Fetching Live..." : "Diagnose Repo"}
        </button>
        <button
          className="btn"
          onClick={() => {
            resetGitHubBreaker();
          }}
        >
          Reset Breaker
        </button>
      </div>

      {report && (
        <div className="section-spacer">
          <div className={`callout ${report.source === "live_github_api" ? "good" : "warn"}`}>
            <ShieldAlert size={15} style={{ flexShrink: 0 }} />
            <div>
              <div>
                <strong>{report.repo}</strong> · source=<span className="mono">{report.source}</span> · breaker=<span className="mono">{report.circuitSnapshot.state}</span>
                {report.httpStatus ? ` · HTTP ${report.httpStatus}` : ""}
              </div>
              <div>{report.summary}</div>
            </div>
          </div>

          {report.source === "live_github_api" && (
            <div className="metrics-strip" style={{ padding: 0, gridTemplateColumns: "repeat(4, minmax(0,1fr))" }}>
              <div className="kpi-card">
                <div className="kpi-label">Stars</div>
                <div className="kpi-value">{report.stars?.toLocaleString()}</div>
              </div>
              <div className="kpi-card">
                <div className="kpi-label">Open Issues</div>
                <div className="kpi-value">{report.openIssuesCount?.toLocaleString()}</div>
              </div>
              <div className="kpi-card">
                <div className="kpi-label">Language</div>
                <div className="kpi-value">{report.language}</div>
              </div>
              <div className="kpi-card">
                <div className="kpi-label">License</div>
                <div className="kpi-value">{report.license}</div>
              </div>
            </div>
          )}

          {report.issues.length > 0 && (
            <div className="data-table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>#</th>
                    <th>Score</th>
                    <th>Category</th>
                    <th>Title</th>
                    <th>Recommended Action</th>
                  </tr>
                </thead>
                <tbody>
                  {report.issues.map((item) => (
                    <tr key={item.number}>
                      <td>
                        <a
                          href={item.url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex"
                          style={{ color: "var(--accent-sky)", textDecoration: "none" }}
                        >
                          #{item.number}
                          <ExternalLink size={10} />
                        </a>
                      </td>
                      <td>
                        <span
                          className={`badge ${
                            item.severityScore >= 75
                              ? "badge-error"
                              : item.severityScore >= 55
                              ? "badge-warn"
                              : "badge-info"
                          }`}
                        >
                          {item.severityScore}
                        </span>
                      </td>
                      <td>{item.triageCategory}</td>
                      <td style={{ fontFamily: "var(--font-sans)" }}>
                        {item.isPullRequest ? "[PR] " : ""}
                        {item.title}
                      </td>
                      <td style={{ fontSize: 10.5, color: "var(--text-secondary)" }}>
                        {item.recommendedAction}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

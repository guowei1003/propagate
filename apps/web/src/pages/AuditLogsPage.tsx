import { useEffect, useState } from "react";
import { api } from "../lib/api";

type AuditLogRow = {
  id: string;
  created_at: string | null;
  task_id: string | null;
  run_id: string | null;
  step_id: string | null;
  actor_type: string;
  actor_id: string;
  tool_name: string;
  raw_command: string;
  matched_rule_id: string | null;
  risk_level: string;
  approved_by: string | null;
  decision: string;
  status: string;
  exit_code: number | null;
  duration_ms: number | null;
};

export function AuditLogsPage() {
  const [rows, setRows] = useState<AuditLogRow[]>([]);
  const [query, setQuery] = useState("");
  const [riskFilter, setRiskFilter] = useState("");
  const [loading, setLoading] = useState(false);

  const loadLogs = async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams();
      if (query.trim()) params.set("q", query.trim());
      if (riskFilter) params.set("risk_level", riskFilter);
      const data = await api.listAuditLogs(params.toString());
      setRows(data as AuditLogRow[]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadLogs();
  }, [riskFilter]);

  return (
    <section className="card">
      <div className="section-heading">
        <div>
          <p className="eyebrow">Audit Trail</p>
          <h3>全局操作与审计日志</h3>
          <p className="muted">只追加记录所有模型工具调用、敏感规则命中、审批人与执行结果（自动脱敏）。</p>
        </div>
        <div className="tag-row">
          <a className="pill" href="/api/v1/audit-logs/export?format=csv">
            导出 CSV
          </a>
          <a className="pill" href="/api/v1/audit-logs/export?format=json">
            导出 JSON
          </a>
        </div>
      </div>

      <div className="tag-row" style={{ marginBottom: "1rem", gap: "0.5rem" }}>
        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="搜索命令、规则 ID 或执行角色..."
          style={{ flex: 1, minWidth: "220px", padding: "0.5rem 0.75rem", borderRadius: "6px", border: "1px solid var(--border, #d1d5db)" }}
        />
        <select
          value={riskFilter}
          onChange={(e) => setRiskFilter(e.target.value)}
          style={{ padding: "0.5rem 0.75rem", borderRadius: "6px", border: "1px solid var(--border, #d1d5db)" }}
        >
          <option value="">全部风险等级</option>
          <option value="low">low</option>
          <option value="medium">medium</option>
          <option value="high">high</option>
          <option value="critical">critical</option>
        </select>
        <button type="button" className="pill" onClick={() => void loadLogs()} style={{ cursor: "pointer" }}>
          筛选
        </button>
      </div>

      {loading ? (
        <p className="muted">加载中...</p>
      ) : rows.length === 0 ? (
        <p className="muted">暂无审计记录。</p>
      ) : (
        <div style={{ overflowX: "auto" }}>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.875rem" }}>
            <thead>
              <tr style={{ textAlign: "left", borderBottom: "1px solid var(--border, #e5e7eb)" }}>
                <th style={{ padding: "0.5rem" }}>时间</th>
                <th style={{ padding: "0.5rem" }}>操作者</th>
                <th style={{ padding: "0.5rem" }}>工具</th>
                <th style={{ padding: "0.5rem" }}>命令/内容</th>
                <th style={{ padding: "0.5rem" }}>规则/风险</th>
                <th style={{ padding: "0.5rem" }}>决策</th>
                <th style={{ padding: "0.5rem" }}>状态</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id} style={{ borderBottom: "1px solid var(--border, #f3f4f6)" }}>
                  <td style={{ padding: "0.5rem", fontFamily: "monospace", whiteSpace: "nowrap" }}>
                    {row.created_at ? row.created_at.slice(0, 19).replace("T", " ") : "-"}
                  </td>
                  <td style={{ padding: "0.5rem" }}>
                    {row.actor_id} <span className="muted">({row.actor_type})</span>
                  </td>
                  <td style={{ padding: "0.5rem", fontFamily: "monospace" }}>{row.tool_name}</td>
                  <td style={{ padding: "0.5rem", fontFamily: "monospace", maxWidth: "320px", overflow: "hidden", textOverflow: "ellipsis" }}>
                    {row.raw_command || "-"}
                  </td>
                  <td style={{ padding: "0.5rem" }}>
                    <span className="pill">{row.risk_level}</span>
                    {row.matched_rule_id && <span className="muted"> {row.matched_rule_id}</span>}
                  </td>
                  <td style={{ padding: "0.5rem" }}>
                    {row.decision}
                    {row.approved_by ? <span className="muted"> ({row.approved_by})</span> : null}
                  </td>
                  <td style={{ padding: "0.5rem" }}>{row.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

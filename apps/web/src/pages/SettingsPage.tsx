import { FormEvent, useEffect, useState } from "react";
import { api } from "../lib/api";

type SystemSettings = {
  default_provider: string;
  default_model: string;
  model_tiers: Record<string, string>;
  sandbox: Record<string, string | number>;
  skills: Record<string, number>;
  circuit_breakers: Record<string, number>;
  ui?: {
    theme?: string;
    density?: string;
    default_locale?: string;
  };
  sensitive_rules: Array<{
    rule_id: string;
    category: string;
    pattern: string;
    action: string;
    risk_level: string;
    description: string;
  }>;
};

type HookTestResult = {
  action: string;
  matched_rule_id: string | null;
  risk_level: string;
  reason: string;
  redacted_command: string;
  side_effect_class: string;
};

export function SettingsPage() {
  const [settings, setSettings] = useState<SystemSettings | null>(null);
  const [toolName, setToolName] = useState("sandbox_shell");
  const [command, setCommand] = useState("rm -rf /tmp/demo");
  const [testResult, setTestResult] = useState<HookTestResult | null>(null);
  const [theme, setTheme] = useState("system");
  const [density, setDensity] = useState("comfortable");
  const [defaultLocale, setDefaultLocale] = useState("en");
  const [saveMessage, setSaveMessage] = useState<string | null>(null);

  useEffect(() => {
    void api.getSettings().then((data) => {
      const parsed = data as SystemSettings;
      setSettings(parsed);
      if (parsed.ui?.theme) setTheme(parsed.ui.theme);
      if (parsed.ui?.density) setDensity(parsed.ui.density);
      if (parsed.ui?.default_locale) setDefaultLocale(parsed.ui.default_locale);
    });
  }, []);

  const handleSaveUi = async (event: FormEvent) => {
    event.preventDefault();
    setSaveMessage(null);
    await api.updateSetting("ui", {
      theme,
      density,
      default_locale: defaultLocale,
    });
    setSaveMessage("界面与主题偏好已持久化保存到数据库。");
  };

  const handleTest = async (event: FormEvent) => {
    event.preventDefault();
    if (!command.trim()) return;
    const result = await api.testHook({ tool_name: toolName, command });
    setTestResult(result as HookTestResult);
  };

  return (
    <section className="card">
      <div className="section-heading">
        <div>
          <p className="eyebrow">System Settings</p>
          <h3>系统配置与敏感命令策略</h3>
          <p className="muted">管理界面偏好、查看模型分层与熔断参数，并实时测试 PreToolUse Hook 拦截规则。</p>
        </div>
      </div>

      {settings && (
        <div className="agent-grid" style={{ marginBottom: "1.25rem" }}>
          <article className="agent-card">
            <h4>模型分层</h4>
            <p className="muted">默认：{settings.default_provider} / {settings.default_model}</p>
            <p style={{ fontFamily: "monospace", fontSize: "0.85rem" }}>
              reasoning: {settings.model_tiers.reasoning}
              <br />
              coding: {settings.model_tiers.coding}
              <br />
              fast: {settings.model_tiers.fast}
            </p>
          </article>
          <article className="agent-card">
            <h4>沙盒与熔断</h4>
            <p style={{ fontFamily: "monospace", fontSize: "0.85rem" }}>
              python_image: {String(settings.sandbox.python_image)}
              <br />
              qa_image: {String(settings.sandbox.qa_image)}
              <br />
              max_step_retries: {settings.circuit_breakers.max_step_retries}
              <br />
              max_run_replans: {settings.circuit_breakers.max_run_replans}
            </p>
          </article>
        </div>
      )}

      <div className="agent-card" style={{ marginBottom: "1.25rem" }}>
        <h4>界面主题与布局偏好（持久化）</h4>
        <form onSubmit={handleSaveUi} className="tag-row" style={{ gap: "0.5rem", marginTop: "0.5rem", flexWrap: "wrap" }}>
          <select
            value={theme}
            onChange={(e) => setTheme(e.target.value)}
            style={{ padding: "0.5rem 0.75rem", borderRadius: "6px", border: "1px solid var(--border, #d1d5db)" }}
          >
            <option value="system">跟随系统 (System)</option>
            <option value="light">浅色 (Light)</option>
            <option value="dark">深色 (Dark)</option>
          </select>
          <select
            value={density}
            onChange={(e) => setDensity(e.target.value)}
            style={{ padding: "0.5rem 0.75rem", borderRadius: "6px", border: "1px solid var(--border, #d1d5db)" }}
          >
            <option value="comfortable">舒适密度 (Comfortable)</option>
            <option value="compact">紧凑密度 (Compact)</option>
          </select>
          <select
            value={defaultLocale}
            onChange={(e) => setDefaultLocale(e.target.value)}
            style={{ padding: "0.5rem 0.75rem", borderRadius: "6px", border: "1px solid var(--border, #d1d5db)" }}
          >
            <option value="en">English (默认)</option>
            <option value="zh-CN">简体中文</option>
          </select>
          <button type="submit" className="pill" style={{ cursor: "pointer" }}>
            保存偏好
          </button>
        </form>
        {saveMessage && <p className="muted" style={{ marginTop: "0.5rem" }}>{saveMessage}</p>}
      </div>

      <div className="agent-card" style={{ marginBottom: "1.25rem" }}>
        <h4>Hook 规则在线测试</h4>
        <form onSubmit={handleTest} className="tag-row" style={{ gap: "0.5rem", marginTop: "0.5rem" }}>
          <select
            value={toolName}
            onChange={(e) => setToolName(e.target.value)}
            style={{ padding: "0.5rem 0.75rem", borderRadius: "6px", border: "1px solid var(--border, #d1d5db)" }}
          >
            <option value="sandbox_shell">sandbox_shell</option>
            <option value="sandbox_python">sandbox_python</option>
            <option value="workspace_write">workspace_write</option>
            <option value="http_allowlist">http_allowlist</option>
          </select>
          <input
            type="text"
            value={command}
            onChange={(e) => setCommand(e.target.value)}
            placeholder="输入要测试的命令..."
            style={{ flex: 1, minWidth: "240px", padding: "0.5rem 0.75rem", fontFamily: "monospace", borderRadius: "6px", border: "1px solid var(--border, #d1d5db)" }}
          />
          <button type="submit" className="pill" style={{ cursor: "pointer" }}>
            测试规则
          </button>
        </form>
        {testResult && (
          <div style={{ marginTop: "0.75rem", fontSize: "0.875rem" }}>
            <span className="pill">{testResult.action}</span>{" "}
            <span className="pill">{testResult.risk_level}</span>{" "}
            <span className="muted">side_effect: {testResult.side_effect_class}</span>
            <p style={{ marginTop: "0.35rem" }}>
              {testResult.reason}
              {testResult.matched_rule_id ? `（命中规则：${testResult.matched_rule_id}）` : ""}
            </p>
          </div>
        )}
      </div>

      {settings && (
        <div className="agent-card">
          <h4>预置敏感命令规则（{settings.sensitive_rules.length}）</h4>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.85rem", marginTop: "0.5rem" }}>
            <thead>
              <tr style={{ textAlign: "left", borderBottom: "1px solid var(--border, #e5e7eb)" }}>
                <th style={{ padding: "0.4rem" }}>规则 ID</th>
                <th style={{ padding: "0.4rem" }}>动作</th>
                <th style={{ padding: "0.4rem" }}>风险</th>
                <th style={{ padding: "0.4rem" }}>说明</th>
              </tr>
            </thead>
            <tbody>
              {settings.sensitive_rules.map((rule) => (
                <tr key={rule.rule_id} style={{ borderBottom: "1px solid var(--border, #f3f4f6)" }}>
                  <td style={{ padding: "0.4rem", fontFamily: "monospace" }}>{rule.rule_id}</td>
                  <td style={{ padding: "0.4rem" }}><span className="pill">{rule.action}</span></td>
                  <td style={{ padding: "0.4rem" }}>{rule.risk_level}</td>
                  <td style={{ padding: "0.4rem" }}>{rule.description}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
